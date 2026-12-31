"""STEP-UP (2026-08-23, §DISCREFINE) — a second factor on a sensitive, non-money action.

Commander's ask: "for resetting agent credentials it would be best to have 2fa enabled."

WHAT THIS IS NOT: a new confirm mechanism. Everything here rides rails that already
exist and are proven in production:

  * `liability_challenges` — server-canonical facts, a nonce, single-use status and
    "expiry is a denial". Mig 0154 made `mandate_id` nullable so an action with no
    mandate behind it can mint one.
  * `PocketApprovals.vue` — already lists pending challenges and approves them with
    a WebAuthn assertion or a TOTP code. A credential reset now simply APPEARS there.
  * `services/webauthn.py` — verifies the assertion against the developer's ENROLLED
    device key and requires the user-verification bit, so the biometric is checked
    server-side rather than asserted by the page.

WHY IT IS CONDITIONAL. Demanding a second factor from a developer who has none would
lock them out of their own agents, and the Commander was explicit that enabling 2FA is
each account's own decision ("everyone can flip enforce on his account by himself").
So the rule is: IF you have a factor, you must use it here; if you have none, the
password stands alone, exactly as before. Within that rule the gate is fail-CLOSED —
a developer WITH a factor who presents a missing, wrong or expired proof is denied,
never waved through.

WHAT BINDS A PROOF TO AN ACTION. The challenge carries server-built facts naming the
action and the agent, and the WebAuthn assertion signs that challenge, so an approval
minted for one agent cannot be replayed onto another. TOTP has no such binding — a
code is a code for 30 seconds — which is why it is the FLOOR and the phone path is
preferred. That difference is stated, not hidden.
"""
from __future__ import annotations

import datetime as _dt
import logging
import secrets
from typing import Awaitable, Callable, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.services import liability as liab

logger = logging.getLogger(__name__)

CHALLENGE_TTL_SECONDS = 120

# The step-up challenges whose consumer takes ONLY an enrolled device's fingerprint (`webauthn_uv`): a chat approval's
# presence (services/chat_approvals), a new device's approval (services/device_enrollment), and ending or escalating a
# funds hold (services/funds_hold). Every other step-up takes the account's code as well (`require` below). The pending
# list labels each challenge from this, so a phone never offers a code the decision behind it will not take.
# V0683 83-DW adds cancelling a waiting device removal and the maintainer's account recovery (services.device_removal):
# both take the fingerprint of an enrolled device (require_device below), never a code. And a device removal's prompt
# (services.device_enrollment.REMOVE_ACTION): a code removes a device by being sent with the removal itself (which then
# waits a day), so the prompt the removal puts on the devices is answered by a device alone. The approve route refuses a
# code on each of these before reading it, and leaves the challenge waiting.
DEVICE_ONLY_ACTIONS = frozenset({"chat.approval", "device_add", "funds_hold.release", "funds_hold.escalate",
                                 "device_removal.cancel", "device_keys.recovery", "device_key_remove"})

# V0683 83-DY: every action type a step-up rail mints a prompt for. Only those rails make such a prompt: the mandate
# confirmations' create route (routers/liability.create_challenge) refuses each of these by name, and a consumer spends
# or answers only a prompt without a mandate (is_step_up_prompt). The device-only ones above; a code or a device for
# placing and renewing a funds hold (services.funds_hold.presence), an agent's credential reset (routers/onboarding),
# switching its client secret off and releasing its own key (routers/agent_key), a
# binding vote and a commons ballot (services.governance_presence); a device's registration challenge
# (services.device_enrollment.REGISTER_ACTION); and the ceiling raise (routers/liability), the one mandate prompt a
# rail of its own mints.
STEP_UP_ACTIONS = DEVICE_ONLY_ACTIONS | frozenset({
    "funds_hold.place", "funds_hold.renew", "agent.reset_credentials", "agent.secret_off", "agent.release_own_key",
    "governance.vote", "commons.ballot",
    "device_register", "cockpit.ceiling_raise"})

# V0683 83-DY: the keys the step-up rails write into a prompt's facts, and the lines the phone and the console show for
# them (components/cockpit/presentation.ts); with them the ceiling raise's (the approval of a ceiling raise writes its
# `ceiling_new`). A mandate confirmation's caller may not set any of them: its prompt never shows a step-up's lines (a
# decision, requests, a vote, a code to type) or carries what a rail's approval acts on. V0683 83-DZ: with them the hand
# acting for an agent, a line only the liability gate's own question carries (services.liability.gate_facts). With them
# the slash a funds hold's escalation lets through (`slash_ref`, `slash_amount`), which that approval acts on. With them what a chat
# decision's single acts will do (`acts`, 91-CA).
STEP_UP_FACT_KEYS = frozenset({
    "act", "acting_hand_did", "action", "acts", "account", "agent_name", "allocation_digest", "also_suspend", "amendment", "approval_ids",
    "artifact_sha256", "asked_at", "ceiling_hours", "ceiling_new", "ceiling_old", "ceiling_scope", "choice", "code",
    "consequence", "conversation_id", "count", "decision", "device", "devices", "due_at", "held_amount", "hold_id",
    "kind", "lasts_hours", "max_amount", "plan_steps", "production_impact", "proposal_id", "proposal_title",
    "purse_did", "reason", "registry", "release_reason", "requests", "scope", "season_id", "season_title", "site",
    "slash_amount", "slash_ref", "source", "submissions", "titles", "total_points", "weight", "when"})

# what a consumer says of a prompt with a mandate behind it
NOT_A_STEP_UP = "the challenge confirms a mandate's act, not this one"


_NO_COLUMN = object()


def is_step_up_prompt(ch) -> bool:
    """V0683 83-DY: the ONE predicate every consumer of a step-up prompt asks, on its pre-checks, its reuse of a waiting
    prompt and its spend alike. A step-up prompt is minted by the rail of the act it confirms (mint_challenge, the device
    registration) and carries no mandate; a prompt with a mandate confirms that mandate's act (the create route, the
    liability gate's own step-up, a ceiling raise) and is never spent on a step-up act or answered as one.
    A row that does not say whether it has a mandate (a row read without the column, a mapping without the key) is not
    a step-up prompt: only a mandate_id that is there and empty makes one."""
    if ch is None:
        return False
    value = getattr(ch, "mandate_id", _NO_COLUMN)
    if value is _NO_COLUMN:
        try:
            value = ch["mandate_id"]
        except (KeyError, IndexError, TypeError):
            return False
    return value is None


def offered_methods(action_type: Optional[str], factors: dict, *, code_allowed: bool = True) -> list:
    """What a pending challenge can be answered with, as the pending list labels it: the enrolled device always, and the
    account's code only where the decision behind the challenge takes one and the account has one. A label for the
    screen, never a gate: each consumer still checks the method of the challenge it spends."""
    if (action_type or "") in DEVICE_ONLY_ACTIONS or not code_allowed or not factors.get("totp"):
        return ["device"]
    return ["device", "totp"]


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


async def available_factors(db: AsyncSession, dev: models.Developer) -> dict:
    """Which second factors this developer can actually produce, right now.

    `device` counts only a device row with an enrolled, unrevoked WebAuthn key —
    an enrolled-but-revoked key is not a factor, and treating it as one would ask
    for a proof that can never be produced.
    """
    totp = bool(getattr(dev, "two_fa_enabled", False) and getattr(dev, "totp_secret", None))
    rows = (await db.execute(
        select(models.DevicePushRegistration.id).where(
            models.DevicePushRegistration.developer_id == dev.id,
            models.DevicePushRegistration.webauthn_public_key.isnot(None),
            models.DevicePushRegistration.key_revoked_at.is_(None),
        )
    )).scalars().all()
    device = len(rows) > 0
    return {"totp": totp, "device": device, "any": totp or device}


async def mint_challenge(db: AsyncSession, dev: models.Developer, *,
                         action_type: str, action_ref: str, facts: dict) -> models.LiabilityChallenge:
    """Create a single-use, mandate-less presence challenge and return it.

    The facts are built by the CALLER from server-side truth and are what the phone
    renders and signs. Nothing the client sent is echoed into them.
    """
    nonce = secrets.token_hex(16)
    chid = liab.new_id("lch")
    ch = models.LiabilityChallenge(
        id=chid,
        mandate_id=None,                      # mig 0154 — no mandate behind this action
        developer_id=dev.id,
        action_type=action_type,
        action_ref=action_ref,
        facts=facts,
        nonce=nonce,
        challenge_hash=liab.challenge_hash_for(facts, nonce),
        status="pending",
        expires_at=_now() + _dt.timedelta(seconds=CHALLENGE_TTL_SECONDS),
    )
    db.add(ch)
    await db.flush()
    return ch


async def consume_approved(db: AsyncSession, dev: models.Developer, challenge_id: str, *,
                           action_type: str, action_ref: str) -> Tuple[bool, str]:
    """Spend an APPROVED challenge for exactly this action. Returns (ok, reason).

    Single-use is enforced by a conditional UPDATE rather than a read-then-write, so
    two racing requests cannot both spend the same approval.
    """
    ch = await db.get(models.LiabilityChallenge, challenge_id)
    if ch is None or ch.developer_id != dev.id:
        return False, "challenge not found"
    if not is_step_up_prompt(ch):
        return False, NOT_A_STEP_UP
    if ch.action_type != action_type or (ch.action_ref or "") != action_ref:
        # The whole point of binding: an approval for agent A is not an approval
        # for agent B, and an approval to reset is not an approval to delete.
        return False, "challenge does not match this action"
    if ch.status != "approved":
        return False, f"challenge is {ch.status}"
    if ch.expires_at <= _now():
        return False, "challenge expired — expiry is a denial"
    spent = await db.execute(text(
        "UPDATE liability_challenges SET status='spent', resolved_at=now() "
        "WHERE id=:c AND status='approved' RETURNING id"
    ), {"c": challenge_id})
    if spent.first() is None:
        return False, "challenge already spent"
    return True, "ok"


async def verify_totp(dev: models.Developer, code: str) -> bool:
    """The floor. Reuses the account's existing 2FA secret — there is no second secret."""
    return liab.verify_totp_for_dev(dev, (code or "").strip())


async def require(db: AsyncSession, dev: models.Developer, *,
                  action_type: str, action_ref: str, facts: dict,
                  totp_code: Optional[str] = None,
                  challenge_id: Optional[str] = None) -> Tuple[bool, Optional[dict]]:
    """The gate. Returns (satisfied, step_up_payload_when_not).

    When the caller has a factor but produced no valid proof, a fresh challenge is
    minted and returned so the client can light up the phone and retry. That is why
    the failure payload is data, not just a message.
    """
    ok, payload, _how = await require_how(db, dev, action_type=action_type, action_ref=action_ref, facts=facts,
                                          totp_code=totp_code, challenge_id=challenge_id)
    return ok, payload


async def require_how(db: AsyncSession, dev: models.Developer, *,
                      action_type: str, action_ref: str, facts: dict,
                      totp_code: Optional[str] = None,
                      challenge_id: Optional[str] = None,
                      reuse_pending: bool = False,
                      before_mint: Optional[Callable[[], Awaitable[None]]] = None,
                      ) -> Tuple[bool, Optional[dict], Optional[str]]:
    """`require`, and how it was satisfied (V0683 83-DW: a caller may treat a device's fingerprint apart from a code):
    'none' (the account has no factor to give), 'totp' (a current code), or the method the approved challenge was
    answered with ('webauthn_uv', 'enclave' or 'totp'). None while unsatisfied.

    V0683 83-DW, for a caller that asks for them: `reuse_pending` answers an ask that is not yet answered (no challenge,
    the challenge it names still waiting, or a code that is not current) with the challenge already waiting for this very
    action, rather than lighting the devices up anew; `before_mint` runs before a new challenge is minted (a cap raises
    there). Both are off by default, so every other caller is unchanged."""
    factors = await available_factors(db, dev)
    if not factors["any"]:
        # No factor to ask for. Say so in the log so an operator reading it knows
        # this reset was password-only by circumstance, not by a skipped check.
        logger.info(
            "[STEPUP] dev %s has no second factor enrolled; %s proceeding on password alone",
            dev.id, action_type,
        )
        return True, None, "none"

    if totp_code and factors["totp"] and await verify_totp(dev, totp_code):
        logger.info("[STEPUP] dev %s satisfied %s with TOTP", dev.id, action_type)
        return True, None, "totp"

    waiting_reason = "that code is not current" if totp_code else "waiting for an enrolled device"
    if challenge_id:
        ok, reason = await consume_approved(
            db, dev, challenge_id, action_type=action_type, action_ref=action_ref
        )
        if ok:
            logger.info("[STEPUP] dev %s satisfied %s with an approved challenge", dev.id, action_type)
            spent = await db.get(models.LiabilityChallenge, challenge_id)
            return True, None, (getattr(spent, "method", None) or "unknown")
        if reuse_pending:
            # the challenge it named is still waiting (or another one for this action is): that one is answered
            waiting = await pending_challenge(db, dev, action_type=action_type, action_ref=action_ref)
            if waiting is not None:
                return False, _payload(waiting, factors, waiting_reason if waiting.id == challenge_id else reason), None
        logger.warning("[STEPUP] dev %s failed %s: %s", dev.id, action_type, reason)
        if before_mint is not None:
            await before_mint()
        ch = await mint_challenge(db, dev, action_type=action_type, action_ref=action_ref, facts=facts)
        return False, _payload(ch, factors, reason), None

    if reuse_pending:
        waiting = await pending_challenge(db, dev, action_type=action_type, action_ref=action_ref)
        if waiting is not None:
            return False, _payload(waiting, factors, waiting_reason), None
    if before_mint is not None:
        await before_mint()
    ch = await mint_challenge(db, dev, action_type=action_type, action_ref=action_ref, facts=facts)
    return False, _payload(ch, factors, "that code is not current" if totp_code and reuse_pending
                           else "second factor required"), None


async def pending_challenge(db: AsyncSession, dev: models.Developer, *, action_type: str,
                            action_ref: str) -> Optional[models.LiabilityChallenge]:
    """The newest step-up prompt (is_step_up_prompt: no mandate behind it) still waiting for exactly this action of this
    account, if any."""
    return (await db.execute(
        select(models.LiabilityChallenge).where(
            models.LiabilityChallenge.developer_id == dev.id,
            models.LiabilityChallenge.mandate_id.is_(None),           # is_step_up_prompt, in the query
            models.LiabilityChallenge.action_type == action_type,
            models.LiabilityChallenge.action_ref == action_ref,
            models.LiabilityChallenge.status == "pending",
            models.LiabilityChallenge.expires_at > _now(),
        ).order_by(models.LiabilityChallenge.created_at.desc()).limit(1))).scalars().first()


async def require_device(db: AsyncSession, dev: models.Developer, *,
                         action_type: str, action_ref: str, facts: dict,
                         challenge_id: Optional[str] = None,
                         no_device: str = "This needs the fingerprint of one of your enrolled devices, and this "
                                          "account has none.",
                         before_mint: Optional[Callable[[], Awaitable[None]]] = None,
                         ) -> Tuple[bool, Optional[dict], bool]:
    """V0683 83-DW: the account's own enrolled device with user verification (`webauthn_uv`) and nothing else: never a
    code, never the password alone. No enrolled device: 403 (`no_device`). A challenge still waiting is answered again as
    it is (a resend does not light the phone up anew); one answered any other way is refused WITHOUT being spent
    (single-use binds answers, not refusals) and a fresh one is minted. Returns (satisfied, 428 payload when not, minted);
    the caller commits, then announces a minted challenge so the phone lights up. `before_mint` runs right before a new
    challenge is minted (V0683 83-DY: a cap raises there; a challenge already waiting is answered without it)."""
    factors = await available_factors(db, dev)
    if not factors["device"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=no_device)
    how = ("Approve it with the fingerprint of an enrolled device (Pocket, Approvals), then send this again with "
           "challenge_id.")
    reason = "an enrolled device confirms this"
    if not challenge_id:
        # asked again before an answer: the challenge already waiting is the one to answer (no second prompt)
        waiting = await pending_challenge(db, dev, action_type=action_type, action_ref=action_ref)
        if waiting is not None:
            return False, {**_payload(waiting, {"device": True, "totp": False}, "waiting for an enrolled device"),
                           "how": how}, False
    if challenge_id:
        ch = await db.get(models.LiabilityChallenge, challenge_id)
        if ch is None or ch.developer_id != dev.id:
            reason = "challenge not found"
        elif not is_step_up_prompt(ch):
            reason = NOT_A_STEP_UP
        elif ch.action_type != action_type or (ch.action_ref or "") != action_ref:
            reason = "challenge does not match this action"
        elif ch.status == "pending" and ch.expires_at > _now():
            return False, {**_payload(ch, {"device": True, "totp": False}, "waiting for an enrolled device"),
                           "how": how}, False
        elif ch.status == "approved" and ch.method != "webauthn_uv":
            reason = (f"the challenge was answered with {ch.method or 'an unknown method'}; this needs the fingerprint "
                      "of an enrolled device")
        else:
            ok, why = await consume_approved(db, dev, challenge_id, action_type=action_type, action_ref=action_ref)
            if ok:
                logger.info("[STEPUP] dev %s satisfied %s with an enrolled device", dev.id, action_type)
                return True, None, False
            reason = why
    if before_mint is not None:
        await before_mint()
    ch = await mint_challenge(db, dev, action_type=action_type, action_ref=action_ref, facts=facts)
    return False, {**_payload(ch, {"device": True, "totp": False}, reason), "how": how}, True


def _payload(ch: models.LiabilityChallenge, factors: dict, reason: str) -> dict:
    return {
        "reason": reason,
        "challenge_id": ch.id,
        "challenge_hash": ch.challenge_hash,
        "facts": ch.facts,
        "expires_at": ch.expires_at.isoformat(),
        "ttl_seconds": CHALLENGE_TTL_SECONDS,
        "methods": [m for m, on in (("device", factors["device"]), ("totp", factors["totp"])) if on],
        "how": (
            "Approve it on your phone (Pocket → Approvals), or resend this request "
            "with a current code from your authenticator app."
        ),
    }
