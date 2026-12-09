"""V0683 83-PH: a person's presence for the physical acts, and for lifting an owner's freeze.

- PHYSICAL_PRESENCE_MODE off | optional | enforce (default off; any other value is served as enforce) covers making a
  permit that names a machine (services/physical_caveats), issued or derived from another by attenuation. optional records the method a proof achieved and does not
  require one; enforce requires one, refuses an API key, and refuses an agent issuing such a permit with no person
  behind it. The method achieved and the credential are recorded truthfully ('none' when none was given).
- Lifting an owner's freeze (services/owner_freeze) needs presence in EVERY mode, from a method enrolled BEFORE the
  freeze was placed (`enrolled_before`): otherwise a session could enrol a first credential and lift. A device
  counts from its WebAuthn enrolment, the two-factor code from the time it was set up; a method whose enrolment time is
  not known (the older enclave key) cannot show it is older and is not heard for the lift.

The proof rides the rails that exist (services/stepup: a challenge with server-built facts, approved on the phone with
a fingerprint or a code; a two-factor code sent with the act). A code proves presence once. The challenge binds the act
the person saw (`action_type`, `ref`), and the posture's method floor applies (services/consent_posture).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select

from agentvault_registry import models

logger = logging.getLogger(__name__)

KEY = "registry:physical:presence:"
USED_SECONDS = 180      # a code is accepted across three 30-second steps (90 s); remembered for twice that
LOCK_SECONDS = 900
MAX_FAILS = 5


class PresenceError(Exception):
    """A refusal with its HTTP status, a code, a sentence, and for a 428 the challenge to approve."""

    def __init__(self, status: int, code: str, detail: str, extra: Optional[Dict[str, Any]] = None):
        self.status, self.code, self.detail, self.extra = status, code, detail, extra or {}
        super().__init__(detail)

    def body(self) -> Dict[str, Any]:
        return {"code": self.code, "detail": self.detail, **self.extra}

    def response(self) -> Any:
        """A JSONResponse, never HTTPException(detail=dict): the problem-details handler would turn a challenge into a
        string."""
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=self.status, content=self.body())


def mode() -> str:
    v = (os.getenv("PHYSICAL_PRESENCE_MODE", "off") or "off").strip().lower()
    return v if v in ("off", "optional", "enforce") else "enforce"


def ref_for(did: str, facts: Dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    return f"{did[:100]}#{digest[:24]}"


def credential() -> str:
    """How the caller signed in: an API key, or a session."""
    from agentvault_registry import security
    if security.presented_api_key_id() is not None or security.presented_api_key_scopes() is not None:
        return "api_key"
    return "session"


def _older(at: Any, before: Optional[dt.datetime]) -> bool:
    """True when `at` is known and earlier than `before` (no `before`: every method counts)."""
    if before is None:
        return True
    if at is None:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=dt.timezone.utc)
    return at < before


async def devices_before(db: Any, dev: Any, before: Optional[dt.datetime]) -> Dict[int, Any]:
    rows = (await db.execute(select(models.DevicePushRegistration).where(
        models.DevicePushRegistration.developer_id == dev.id,
        models.DevicePushRegistration.webauthn_public_key.isnot(None),
        models.DevicePushRegistration.key_revoked_at.is_(None)))).scalars().all()
    return {r.id: r for r in rows if before is None or _older(r.webauthn_enrolled_at, before)}


def totp_before(dev: Any, before: Optional[dt.datetime]) -> bool:
    on = bool(getattr(dev, "two_fa_enabled", False) and getattr(dev, "totp_secret", None))
    return on and (before is None or _older(getattr(dev, "two_fa_verified_at", None), before))


async def _totp_once(dev: Any, code: str) -> None:
    from agentvault_registry.services import liability
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
    except Exception:  # noqa: BLE001  an unreachable store is no store: refuse
        r = None
    if r is None:
        raise PresenceError(503, "presence_unchecked", "this registry cannot check right now that a code is used once: "
                                                       "try again shortly, or approve the act on your phone")
    fails_key = f"{KEY}fail:{dev.id}"
    if int(await r.get(fails_key) or 0) >= MAX_FAILS:
        raise PresenceError(429, "presence_locked", "too many wrong codes: try again in a few minutes, or approve the act "
                                                    "on your phone")
    if not liability.verify_totp_for_dev(dev, code):
        if int(await r.incr(fails_key)) == 1:
            await r.expire(fails_key, LOCK_SECONDS)
        raise PresenceError(403, "presence_failed", "the two-factor code did not verify: nothing changed")
    used_key = f"{KEY}used:{dev.id}:{hashlib.sha256(code.encode()).hexdigest()}"
    if not await r.set(used_key, "1", nx=True, ex=USED_SECONDS):
        raise PresenceError(403, "presence_replayed", "this code was used already: wait for the next one")
    await r.delete(fails_key)


async def _floor_ok(db: Any, agent_did: str, method: str) -> Tuple[bool, str]:
    from agentvault_registry.services import consent_posture as cp
    _name, b = await cp.for_agent(db, agent_did)
    ok, _code, floor = cp.method_allowed(b, method)
    return ok, floor


async def prove(db: Any, dev: Any, *, agent_did: str, action_type: str, facts: Dict[str, Any],
                totp_code: Optional[str] = None, challenge_id: Optional[str] = None,
                enrolled_before: Optional[dt.datetime] = None, title: str, message: str) -> Tuple[str, Optional[int]]:
    """A person's presence for one act. Returns (method, device_id): 'webauthn_uv' (the phone's fingerprint), 'totp'.
    Raises PresenceError: 403 when no method can be heard (none, none older than `enrolled_before`, an API key, a wrong
    or used code, a method below the posture's floor), 428 with a fresh challenge to approve and send again with
    challenge_id. A challenge answered in a way that cannot be heard is refused without being spent."""
    if credential() == "api_key":
        raise PresenceError(403, "presence_api_key", "this act is taken by a person signed in, with presence: an API key "
                                                     "cannot take it")
    from agentvault_registry.services import stepup
    devices = await devices_before(db, dev, enrolled_before)
    totp = totp_before(dev, enrolled_before)
    if not devices and not totp:
        if enrolled_before is not None:
            raise PresenceError(403, "no_presence_method_before", "no presence method of this account is older than the "
                                "freeze (a phone enrolled before it, or a two-factor code set up before it): an "
                                "administrator can lift it (the support desk)")
        raise PresenceError(403, "second_factor_required", "this act needs a second factor: turn on two-factor sign-in "
                                                           "or enrol a phone")
    ref = ref_for(agent_did, facts)
    reason = "a person's presence is needed for this act"
    if totp_code:
        if not totp:
            reason = ("this account's two-factor code is newer than the freeze: approve on a phone enrolled before it"
                      if enrolled_before is not None and getattr(dev, "two_fa_enabled", False)
                      else "this account has no two-factor code: approve the act on your phone")
            raise PresenceError(403, "presence_failed", reason)
        ok, floor = await _floor_ok(db, agent_did, "totp")
        if not ok:
            raise PresenceError(403, "method_below_floor", f"a two-factor code is below this posture's floor ({floor}): "
                                                           "approve the act on your phone")
        await _totp_once(dev, str(totp_code).strip())
        return "totp", None
    if challenge_id:
        ch = await db.get(models.LiabilityChallenge, challenge_id)
        if ch is None or ch.developer_id != dev.id:
            reason = "challenge not found"
        elif not stepup.is_step_up_prompt(ch):          # V0683 83-DY: a mandate's confirmation never stands for this act
            reason = stepup.NOT_A_STEP_UP
        elif ch.action_type != action_type or (ch.action_ref or "") != ref:
            reason = "the challenge was approved for a different act"
        elif ch.status == "approved" and ch.method == "webauthn_uv" and ch.device_id not in devices:
            reason = "the phone that approved is not enrolled from before this freeze" if enrolled_before else \
                "the phone that approved is no longer enrolled"
        elif ch.status == "approved" and ch.method == "totp" and not totp:
            reason = "the two-factor code that approved is newer than the freeze"
        elif ch.status == "approved" and ch.method not in ("webauthn_uv", "totp"):
            reason = f"the challenge was answered with {ch.method or 'an unknown method'}, which cannot be heard here"
        elif ch.status == "approved" and not (await _floor_ok(db, agent_did, ch.method))[0]:
            reason = f"the challenge was answered with {ch.method}, below this posture's floor"
        else:
            method, device_id = ch.method, ch.device_id
            ok, why = await stepup.consume_approved(db, dev, challenge_id, action_type=action_type, action_ref=ref)
            if ok:
                return method, (device_id if method == "webauthn_uv" else None)
            reason = why
    ch = await stepup.mint_challenge(db, dev, action_type=action_type, action_ref=ref, facts=facts)
    await db.commit()   # the phone must find the row the cue names
    from agentvault_registry.services.governance_presence import announce_challenge
    await announce_challenge(int(dev.id), ch.id, action_type=action_type, title=title[:80], message=message[:180])
    methods = [m for m, on in (("device", bool(devices)), ("totp", totp)) if on]
    raise PresenceError(428, "step_up_required",
                        "Confirm this act on your phone (Pocket, Approvals)" + (" or with a current code" if totp else "")
                        + ", then send it again with challenge_id.",
                        extra={"reason": reason, "step_up": {
                            "challenge_id": ch.id, "challenge_hash": ch.challenge_hash, "facts": ch.facts,
                            "expires_at": ch.expires_at.isoformat(), "ttl_seconds": stepup.CHALLENGE_TTL_SECONDS,
                            "methods": methods}})


async def for_permit(db: Any, dev: Optional[Any], *, agent_did: str, facts: Dict[str, Any],
                     totp_code: Optional[str] = None, challenge_id: Optional[str] = None) -> Dict[str, Any]:
    """PHYSICAL_PRESENCE_MODE for a permit that names a machine. Returns what to record: {mode, method, credential}."""
    m = mode()
    cred = "agent" if dev is None else credential()
    if m == "off":
        return {"mode": m, "method": "none", "credential": cred}
    if dev is None:
        if m == "enforce":
            raise PresenceError(403, "physical_presence_needs_a_person", "a permit that names a machine is issued by its "
                                "owner, signed in, with presence (the owner's route): an agent alone cannot issue it")
        return {"mode": m, "method": "none", "credential": cred}
    if m == "optional" and not totp_code and not challenge_id:
        return {"mode": m, "method": "none", "credential": cred}
    if m == "optional" and cred == "api_key":
        return {"mode": m, "method": "none", "credential": cred}
    method, device_id = await prove(db, dev, agent_did=agent_did, action_type="permit.physical", facts=facts,
                                    totp_code=totp_code, challenge_id=challenge_id, title="Confirm a machine's permit",
                                    message=f"Issue a permit that names a machine for {agent_did}")
    out = {"mode": m, "method": method, "credential": cred}
    if device_id is not None:
        out["device_id"] = device_id
    return out
