"""D6-850 — how a device credential joins (and leaves) an account.

A device credential (a WebAuthn key with user verification) answers every `webauthn_uv` presence challenge: the
Cockpit's confirms, governance presence, the credential-reset step-up, a chat approval's presence, a phone-approved
sign-in. So adding one is held to the standard of what it unlocks:

  1. a person signed in (a session, never an API key, whatever its scopes);
  2. a registration challenge THIS server issued, used once and within REGISTRATION_TTL_SECONDS, echoed back in the
     clientDataJSON the authenticator saw (services.webauthn.verify_registration checks the rest of the ceremony);
  3. once the account holds an enrolled device, the approval of one of them: a step-up challenge on the existing rail
     (services.stepup, Pocket's Approvals), answered with that device's fingerprint (method `webauthn_uv`), bound to
     this registration and this credential. A code is not a device.

Removing a live credential takes the account's second factor (stepup.require: an enrolled device or a code), so a
removal cannot be the way back to "no device yet". V0683 83-DW: only a removal confirmed on one of the account's enrolled
devices happens at once; one confirmed by a code alone (or asked with no factor to give) waits, as does the maintainer's
account recovery path (routers.liability, the admin route), announced at once and cancellable by any enrolled device
(services.device_removal). A new device's approval takes the code that device shows, typed on the approving one.

The registration challenge rides `liability_challenges` (mig 0132/0154) under its own action type and status
(`issued`, then `consumed` or `expired`), so it never appears among the presence challenges a person approves.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import logging
import math
import secrets
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.services import liability as liab
from agentvault_registry.services import stepup

logger = logging.getLogger(__name__)

REGISTER_ACTION = "device_register"      # the registration challenge (status issued -> consumed | expired)
CONFIRM_ACTION = "device_add"            # the step-up that approves a new device (an enrolled one, or a first one's code)
REMOVE_ACTION = "device_key_remove"      # removing a live device credential
RECOVERY_ACTION = "device_keys.recovery"  # the maintainer's account recovery (services.device_removal.RECOVERY_ACTION)
# V0683 83-DW: approved with the code the asking screen shows; V0683 83-DX: the account recovery's prompt too
MATCHED_ACTIONS = (CONFIRM_ACTION, REMOVE_ACTION, RECOVERY_ACTION)
REGISTRATION_TTL_SECONDS = 600           # the ceremony plus the walk to an enrolled device
KEEP_ISSUED = 5                          # unused registration challenges kept per account
DEVICE_METHODS = ("webauthn_uv",)        # what may approve a new device
PROMPTS_PER_HOUR = 3                     # prompts of one kind an account receives in an hour (then 429): no tired yes
MATCH_CODE_TRIES = 3                     # wrong codes one approval takes; the last one refuses the new device
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"   # no 0/O, 1/I/L


class StepUpProofIn(BaseModel):
    """The account's second factor for removing a live key: a code, or a challenge an enrolled device approved.
    In the body, never the query (a query string lands in the access log)."""
    totp_code: Optional[str] = Field(None, max_length=12)
    challenge_id: Optional[str] = Field(None, max_length=64)


# V0683 83-PC: which device holds a new key, read from the browser's User-Agent in a fixed vocabulary (the header itself is
# never stored or shown): the row's label ("Chrome on Android") and its form, a phone or a desk. A screen that waits for
# another device to approve this one names the enrolled devices by them. Order matters: Android and iOS agents also say
# "Linux" or "Mac OS X", and Edge and Opera also say "Chrome/".
_UA_SYSTEMS = (("Android", "Android", "phone"), ("iPhone", "iPhone", "phone"), ("iPad", "iPad", "phone"),
               ("CrOS", "ChromeOS", "desk"), ("Windows", "Windows", "desk"), ("Macintosh", "macOS", "desk"),
               ("Mac OS X", "macOS", "desk"), ("Linux", "Linux", "desk"))
_UA_BROWSERS = (("Edg/", "Edge"), ("EdgA/", "Edge"), ("EdgiOS/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser/", "Samsung Internet"),
                ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"), ("CriOS/", "Chrome"), ("Chrome/", "Chrome"),
                ("Safari/", "Safari"))
UNNAMED_DEVICE_LABEL = "This device"


def describe_user_agent(user_agent: Optional[str]) -> Tuple[str, Optional[str]]:
    """(label, form) for a key's device row: "<browser> on <system>" and "phone" or "desk"; the unnamed label and no form
    where the agent names no system this list knows."""
    ua = str(user_agent or "")[:512]
    for needle, system, form in _UA_SYSTEMS:
        if needle in ua:
            browser = next((name for mark, name in _UA_BROWSERS if mark in ua), "A browser")
            return f"{browser} on {system}", form
    return UNNAMED_DEVICE_LABEL, None


_MATCH_CODE_LABEL = b"device-match-code\x00"


def match_code(credential_id: str) -> str:
    """Six characters the NEW device shows and the person types on an enrolled one (V0683 83-DW, number matching), so the
    approval names the device in front of them and a reflex approval cannot pass. Derived from the credential id under a
    label of its own: the approval's action_ref carries a hash of the same id with no label (confirm_action_ref), and the
    code must not be computable from anything an approving device is sent. The console computes the same code on the new
    device (services/cockpit/deviceKey.ts, matchCode)."""
    digest = hashlib.sha256(_MATCH_CODE_LABEL + credential_id.encode()).digest()
    chars = "".join(_CODE_ALPHABET[b % len(_CODE_ALPHABET)] for b in digest[:6])
    return f"{chars[:3]}-{chars[3:]}"


def new_match_code() -> str:
    """Six characters a device removal's prompt carries (V0683 83-DW, number matching as for a new device): shown on the
    screen that asked the removal, typed on the approving device, and never sent to it. Random for each prompt."""
    chars = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
    return f"{chars[:3]}-{chars[3:]}"


def typed_code_matches(expected: Optional[str], typed: Optional[str]) -> bool:
    """A typed code against the stored one, case and separators aside, in constant time."""
    want = "".join(c for c in str(expected or "").upper() if c in _CODE_ALPHABET)
    got = "".join(c for c in str(typed or "").upper() if c in _CODE_ALPHABET)
    return bool(want) and hmac.compare_digest(want, got)


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def refuse_api_key(what: str = "A device credential is added or removed") -> None:
    """403 when an API key authenticated this request (presented_api_key_* is None for a session)."""
    from agentvault_registry.security import presented_api_key_id, presented_api_key_scopes
    if presented_api_key_id() is not None or presented_api_key_scopes() is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail=f"{what} signed in, in the console or in Pocket; an API key cannot do it.")


# ── the registration challenge ──────────────────────────────────────────────────────────────────

async def issue_registration_challenge(db: AsyncSession, dev: Any, *, scope: str = "self") -> models.LiabilityChallenge:
    """Mint the challenge a registration must echo. Older unused ones of this account beyond KEEP_ISSUED (and any
    past their time) are retired first, so asking for options again and again holds a handful of rows, not a pile."""
    await db.execute(text(
        "UPDATE liability_challenges SET status = 'expired', resolved_at = now() "
        "WHERE developer_id = :d AND action_type = :a AND status = 'issued' AND (expires_at <= now() OR id IN ("
        "SELECT id FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND status = 'issued' "
        "ORDER BY created_at DESC OFFSET :k))"),
        {"d": dev.id, "a": REGISTER_ACTION, "k": KEEP_ISSUED - 1})
    nonce = secrets.token_hex(16)
    facts = {"action": "register_device_credential", "scope": scope}
    ch = models.LiabilityChallenge(
        id=liab.new_id("lch"), mandate_id=None, developer_id=dev.id,
        action_type=REGISTER_ACTION, action_ref=scope, facts=facts, nonce=nonce,
        challenge_hash=liab.challenge_hash_for(facts, nonce), status="issued",
        expires_at=_now() + _dt.timedelta(seconds=REGISTRATION_TTL_SECONDS),
    )
    db.add(ch)
    await db.flush()
    return ch


def webauthn_challenge_of(ch: Any) -> str:
    """The challenge as the browser receives and echoes it: the hash's bytes, base64url (as every presence challenge)."""
    return liab.b64u_from_hex(ch.challenge_hash)


async def find_registration_challenge(db: AsyncSession, dev: Any, echoed_b64u: Optional[str], *,
                                      scope: str = "self") -> Optional[Any]:
    """The issued, unexpired registration challenge of this account the clientDataJSON echoed, or None."""
    from agentvault_registry.services.webauthn import b64u_decode
    if not echoed_b64u:
        return None
    try:
        hex_hash = b64u_decode(echoed_b64u).hex()
    except Exception:
        return None
    row = (await db.execute(text(
        "SELECT id, developer_id, challenge_hash, action_ref, expires_at, status FROM liability_challenges "
        "WHERE developer_id = :d AND action_type = :a AND challenge_hash = :h AND status = 'issued' "
        "AND mandate_id IS NULL LIMIT 1"),                     # V0683 83-DY: is_step_up_prompt, in the query
        {"d": dev.id, "a": REGISTER_ACTION, "h": hex_hash})).first()
    if row is None or (getattr(row, "action_ref", None) or "") != scope:
        return None
    exp = getattr(row, "expires_at", None)
    if exp is None or exp <= _now():
        return None
    return row


async def spend_registration_challenge(db: AsyncSession, ch: Any) -> bool:
    """Single use, by a guarded UPDATE: two racing registrations cannot both spend it."""
    res = await db.execute(text(
        "UPDATE liability_challenges SET status = 'consumed', resolved_at = now() "
        "WHERE id = :c AND status = 'issued' AND mandate_id IS NULL RETURNING id"),   # V0683 83-DY: is_step_up_prompt
        {"c": ch.id})
    return res.first() is not None


# ── who already holds a device ──────────────────────────────────────────────────────────────────

async def live_row_for_credential(db: AsyncSession, dev_id: int, credential_id: str,
                                  public_key: str) -> Optional[int]:
    """The device row on which THIS credential (its id AND its public key) is already enrolled and live: re-enrolling
    it adds no new trust. The id alone is not enough: ids are listed to the account (/devices/mine), so a known id
    carrying another key is a new credential."""
    row = (await db.execute(text(
        "SELECT id FROM device_push_registrations WHERE developer_id = :d AND webauthn_credential_id = :c "
        "AND webauthn_public_key = :k AND key_revoked_at IS NULL LIMIT 1"),
        {"d": dev_id, "c": credential_id, "k": public_key})).first()
    return int(row[0]) if row is not None else None


async def holds_enrolled_device(db: AsyncSession, dev: Any) -> bool:
    """The step-up rail's own answer (an unrevoked WebAuthn key), so 'has a device' means one thing everywhere."""
    return bool((await stepup.available_factors(db, dev)).get("device"))


# ── an enrolled device approves a new one ───────────────────────────────────────────────────────

def confirm_action_ref(registration_id: str, credential_id: str) -> str:
    """Binds the approval to THIS registration and THIS credential: it cannot be spent on another device."""
    return f"device_add:{registration_id}:{hashlib.sha256(credential_id.encode()).hexdigest()[:24]}"


def _step_up_body(ch: Any, reason: str, *, methods: Tuple[str, ...] = ("device",)) -> Dict[str, Any]:
    by_code = "device" not in methods
    return {
        "error": "step_up_required",
        # V0684 84-DA: with what it is approved (an enrolled device's fingerprint or screen lock), and that a device
        # that is not enrolled cannot approve it
        "message": ("Enter a current code from your authenticator app to add this first device." if by_code else
                    "Approve this new device on one of your enrolled devices, with that device's fingerprint or screen "
                    "lock: open Approvals there (on a phone, Pocket, Approvals; on a desk, Pocket mode, then Approvals) "
                    f"and type the code {(ch.facts or {}).get('code', '')} shown here. A device that is not enrolled "
                    "cannot approve it. This device finishes the enrolment once it is approved."),
        "step_up": {
            "reason": reason,
            "challenge_id": ch.id,
            "challenge_hash": ch.challenge_hash,
            "facts": ch.facts,
            "expires_at": ch.expires_at.isoformat() if hasattr(ch.expires_at, "isoformat") else str(ch.expires_at),
            "ttl_seconds": stepup.CHALLENGE_TTL_SECONDS,
            "methods": list(methods),
            "how": ("Send this enrolment again with totp_code." if by_code else
                    "Approve it with the fingerprint of an enrolled device and the code this device shows, then send "
                    "this enrolment again with confirm_challenge_id."),
        },
    }


_CAP_WORDS = {CONFIRM_ACTION: "approve {n} new devices", REMOVE_ACTION: "confirm {n} device removals",
              RECOVERY_ACTION: "confirm {n} account recoveries"}   # V0683 83-DY: the recovery's prompt is capped too


async def prompt_cap(db: AsyncSession, dev: Any, action_type: str = CONFIRM_ACTION) -> None:
    """429 once this account received PROMPTS_PER_HOUR prompts of this kind in the last hour (a new device's, a device
    removal's, or an account recovery's): someone holding a stolen session must not be able to ask again and again until a tired person
    taps approve.

    V0684 84-DA: the refusal says when a new prompt can be asked: the moment the oldest of the last PROMPTS_PER_HOUR
    prompts leaves the hour (Retry-After, in seconds, and the time in the sentence). The cap and its window are
    unchanged.

    V0684 83-EA: counted under one lock per account and kind, held until the caller's transaction ends (its prompt is
    minted and committed in it), so requests that arrive together are counted one after the other and cannot pass the
    cap together."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                     {"k": f"device-prompt-cap:{int(dev.id)}:{action_type}"})
    n = (await db.execute(text(
        "SELECT count(*) FROM liability_challenges WHERE developer_id = :d AND action_type = :a "
        "AND created_at > now() - interval '1 hour'"), {"d": dev.id, "a": action_type})).scalar() or 0
    if int(n) >= PROMPTS_PER_HOUR:
        row = (await db.execute(text(
            "SELECT created_at + interval '1 hour' AS opens_at, "
            "EXTRACT(EPOCH FROM (created_at + interval '1 hour' - now())) AS wait_s "
            "FROM liability_challenges WHERE developer_id = :d AND action_type = :a "
            "AND created_at > now() - interval '1 hour' ORDER BY created_at DESC OFFSET :k LIMIT 1"),
            {"d": dev.id, "a": action_type, "k": PROMPTS_PER_HOUR - 1})).first()
        wait_s = max(1, math.ceil(float(row[1]))) if row is not None and row[1] is not None else 3600
        opens = row[0] if row is not None and row[0] is not None else None
        minutes = max(1, math.ceil(wait_s / 60))
        if isinstance(opens, _dt.datetime) and opens.tzinfo is None:
            opens = opens.replace(tzinfo=_dt.timezone.utc)
        if isinstance(opens, _dt.datetime) and (opens.second or opens.microsecond):
            # said to the minute, so the minute after the moment: a retry at the minute said is let in (the minute the
            # moment falls in could be up to 59 seconds early, and a retry then refused again)
            opens = opens.replace(second=0, microsecond=0) + _dt.timedelta(minutes=1)
        when = (f"at {opens.astimezone(_dt.timezone.utc).strftime('%H:%M')} UTC, in "
                if isinstance(opens, _dt.datetime) else "in ")
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, headers={"Retry-After": str(wait_s)},
                            detail=f"This account was asked to {_CAP_WORDS[action_type].format(n=PROMPTS_PER_HOUR)} in "
                                   f"the last hour; a new one can be asked {when}{minutes} "
                                   f"minute{'' if minutes == 1 else 's'}.")


async def refuse_after_denial(db: AsyncSession, registration: Any) -> None:
    """The account's own device said no: this registration ends here (403) and asks nobody again. A new attempt
    needs new options and is held to the hourly cap."""
    await db.execute(text(
        "UPDATE liability_challenges SET status = 'expired', resolved_at = now() WHERE id = :c AND status = 'issued'"),
        {"c": registration.id})
    await db.commit()
    raise HTTPException(status.HTTP_403_FORBIDDEN,
                        detail="An enrolled device declined this new device, or the code typed there did not match. "
                               "Nothing was added.")


def _device_facts(credential_id: str, rp_id: str) -> Dict[str, Any]:
    # `code` stays on the server and goes to the NEW device only (its 428); the pending list leaves it out
    return {
        "action": "Add a new device to your account",
        "code": match_code(credential_id),
        "site": rp_id,
        "asked_at": _now().strftime("%Y-%m-%d %H:%M UTC"),
        "consequence": "Approve only if you are adding this device yourself: type the code it shows. It will confirm "
                       "actions as you.",
    }


async def _code_misses(challenge_id: str) -> Optional[int]:
    """Counts one wrong code against this approval (Redis, kept a little past the challenge's life); None when it
    cannot be counted."""
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is None:
            return None
        key = f"cockpit:codemiss:{challenge_id}"
        n = await r.incr(key)
        await r.expire(key, 2 * stepup.CHALLENGE_TTL_SECONDS)
        return int(n)
    except Exception:  # noqa: BLE001 — not counted: the caller takes it as the last try
        logger.warning("[DEVICE-ENROL] a wrong code for %s was not counted", challenge_id, exc_info=True)
        return None


# where the code an approval takes is shown, what the approval does, and what a refusal ends
_CODE_WORDS = {
    CONFIRM_ACTION: ("the new device shows", "adds a device", "the new device was refused. It can ask again."),
    REMOVE_ACTION: ("the screen that asked this removal shows", "removes a device",
                    "this removal was refused. The screen that asked it can ask again."),
    RECOVERY_ACTION: ("the screen that asked this account recovery shows", "removes an account's device keys",
                      "this account recovery was refused. The screen that asked it can ask again."),
}


async def check_typed_code(db: AsyncSession, dev: Any, ch: Any, typed: Optional[str]) -> None:
    """V0683 83-DW: a new device's approval takes the code that device shows, and a device removal's the code the
    screen that asked it shows, typed on the approving device, which is never sent it. No code at all is asked for again
    (403) and counts nothing. A wrong code is recorded like a denied attempt; the MATCH_CODE_TRIES-th refuses the prompt
    (the challenge is denied, so the asking side's next try ends there), and a wrong code that cannot be counted is the
    last try. Returns only when the code matches."""
    source, does, refused = _CODE_WORDS.get(getattr(ch, "action_type", None), _CODE_WORDS[CONFIRM_ACTION])
    if typed_code_matches((ch.facts or {}).get("code"), typed):
        return
    if not str(typed or "").strip():
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={
            "error": "match_code_required",
            "message": f"Type the code {source}: this approval {does} only with it."})
    misses = await _code_misses(ch.id)
    left = max(0, MATCH_CODE_TRIES - misses) if misses is not None else 0
    from agentvault_registry.services.admin_audit import log_liability_action
    await log_liability_action(db, action="challenge_denied", actor_type="dev", actor_id=str(dev.id),
                               target_type="liability_challenge", target_id=ch.id, outcome="denied",
                               severity="warning", details={"reason": "code_mismatch", "tries_left": left})
    if left > 0:
        await db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={
            "error": "match_code_mismatch", "tries_left": left,
            "message": f"That is not the code {source}. {left} {'try' if left == 1 else 'tries'} left."})
    await db.execute(text("UPDATE liability_challenges SET status='denied', resolved_at=now() "
                          "WHERE id=:c AND status='pending'"), {"c": ch.id})
    await db.commit()
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail={
        "error": "match_code_refused", "tries_left": 0,
        "message": f"That is not the code {source}, again: {refused}"})


async def device_approval(db: AsyncSession, dev: Any, *, registration: Any, credential_id: str, rp_id: str,
                          confirm_challenge_id: Optional[str]) -> Tuple[bool, Optional[Dict[str, Any]], bool]:
    """(approved, step_up_body, minted). Approved: the challenge was approved by an enrolled device's fingerprint and
    is now spent. Otherwise the body to answer 428 with; `minted` says a fresh challenge exists that the caller must
    commit and announce. A challenge still waiting is answered again as it is (a client may resend while it waits:
    each resend must not light the phone up anew). A DENIED challenge ends the registration (403); every new prompt
    passes the hourly cap first (429).

    V0684 84-DA: one press asks once. A press is one registration of one credential (its `confirm_action_ref`), and
    once it has asked, each later send of it is answered from that ask and nothing more is asked: while the ask waits
    it is answered as it is; an enrolled device's approval is spent by the send that names it; an approval given with
    a code refuses the press (403); an ask that lapsed ends it (410), and one already spent too (409). None of these
    mints or counts an ask. A new press (new options, so a new registration) asks as before. The press's sends are
    answered one at a time (its registration's row is held until the caller commits), so two that arrive together
    cannot both ask."""
    action_ref = confirm_action_ref(registration.id, credential_id)
    await db.execute(text("SELECT id FROM liability_challenges WHERE id = :r FOR UPDATE"), {"r": registration.id})
    named = await db.get(models.LiabilityChallenge, confirm_challenge_id) if confirm_challenge_id else None
    ask = await _this_press_ask(db, dev, action_ref)
    if ask is None and _asked_by_this_press(named, dev, action_ref):
        ask = named
    if ask is not None:
        return await _answer_from_the_ask(db, dev, ask, registration=registration, action_ref=action_ref,
                                          named=named is not None and named.id == ask.id)
    reason = "an enrolled device approves a new one"
    if confirm_challenge_id:
        if named is None or named.developer_id != dev.id:
            reason = "challenge not found"
        elif not stepup.is_step_up_prompt(named):          # V0683 83-DY: a mandate's confirmation never adds a device
            reason = stepup.NOT_A_STEP_UP
        else:
            reason = "the challenge was minted for a different device"
    await prompt_cap(db, dev)
    ch = await stepup.mint_challenge(db, dev, action_type=CONFIRM_ACTION, action_ref=action_ref,
                                     facts=_device_facts(credential_id, rp_id))
    return False, _step_up_body(ch, reason), True


def _asked_by_this_press(ch: Any, dev: Any, action_ref: str) -> bool:
    """V0684 84-DA: the ask this press made: this account's new-device prompt for this registration and credential."""
    return (ch is not None and ch.developer_id == dev.id and stepup.is_step_up_prompt(ch)
            and ch.action_type == CONFIRM_ACTION and (ch.action_ref or "") == action_ref)


async def _this_press_ask(db: AsyncSession, dev: Any, action_ref: str) -> Optional[Any]:
    """V0684 84-DA: the newest ask this press made, whichever challenge a send names (none, an older one, another)."""
    row = (await db.execute(text(
        "SELECT id FROM liability_challenges WHERE developer_id = :d AND action_type = :a AND action_ref = :r "
        "AND mandate_id IS NULL ORDER BY created_at DESC, id DESC LIMIT 1"),
        {"d": dev.id, "a": CONFIRM_ACTION, "r": action_ref})).first()
    ch = await db.get(models.LiabilityChallenge, row[0]) if row is not None else None
    return ch if _asked_by_this_press(ch, dev, action_ref) else None


ASK_LAPSED = ("This new device's ask lapsed before an enrolled device approved it. Nothing was added, and nobody was "
              "asked again: enrol again to ask once more.")
ASK_SPENT = ("This new device's ask was already used by an earlier send of this registration. Nothing more was asked: "
             "enrol again to ask once more.")


async def _answer_from_the_ask(db: AsyncSession, dev: Any, ask: Any, *, registration: Any, action_ref: str,
                               named: bool) -> Tuple[bool, Optional[Dict[str, Any]], bool]:
    """V0684 84-DA: a later send of a press that already asked, answered from its ask; nothing is minted or counted."""
    live = ask.expires_at > _now()
    if ask.status == "denied":
        await refuse_after_denial(db, registration)
    if ask.status == "pending" and live:
        return False, _step_up_body(ask, "waiting for an enrolled device to approve"), False
    if ask.status == "approved" and ask.method not in DEVICE_METHODS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=(
            f"This new device's ask was answered with {ask.method or 'an unknown method'}: a new device needs the "
            "fingerprint or screen lock of an enrolled device, not a code. Nothing was added, and nobody was asked "
            "again: enrol again to ask once more."))
    if ask.status == "approved" and live:
        if not named:
            # approved for this very press: the device sends again naming it (an approval is spent only when named)
            return False, _step_up_body(ask, "approved on an enrolled device: send this registration again naming it"), False
        ok, why = await stepup.consume_approved(db, dev, ask.id, action_type=CONFIRM_ACTION, action_ref=action_ref)
        if ok:
            return True, None, False
        if "spent" in why:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=ASK_SPENT)
    if ask.status == "spent":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=ASK_SPENT)
    raise HTTPException(status.HTTP_410_GONE, detail=ASK_LAPSED)


def has_code_factor(dev: Any) -> bool:
    """2FA is on: the account has an authenticator code to give (stepup.available_factors' own test)."""
    return bool(getattr(dev, "two_fa_enabled", False) and getattr(dev, "totp_secret", None))


async def first_device_code(db: AsyncSession, dev: Any, *, registration: Any, credential_id: str, rp_id: str,
                            totp_code: Optional[str]) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """The FIRST device of an account with 2FA on takes a current authenticator code (no device exists yet to
    approve it). Without 2FA the signed-in session and the server's challenge stand alone, as stepup's doctrine
    says: a factor the account does not have is not asked for."""
    if totp_code and await stepup.verify_totp(dev, totp_code):
        return True, None
    await prompt_cap(db, dev)
    ch = await stepup.mint_challenge(db, dev, action_type=CONFIRM_ACTION,
                                     action_ref=confirm_action_ref(registration.id, credential_id),
                                     facts=_device_facts(credential_id, rp_id))
    # No device approves a first device: its code is the whole step. The challenge was left pending, and Pocket lists
    # an account's pending challenges, so a stale "Add a new device" card stayed in Approvals once the code had
    # enrolled the device. It is resolved as it is minted. The hourly cap (prompt_cap) still counts it, which is what
    # bounds the codes this step can be asked with, and the 428 keeps the challenge id the console reads.
    ch.status = "expired"
    ch.resolved_at = _dt.datetime.now(_dt.timezone.utc)
    reason = "that code is not current" if totp_code else "a first device takes a code from your authenticator app"
    return False, _step_up_body(ch, reason, methods=("totp",))


def tell_the_account(dev_id: int, *, title: str, message: str) -> None:
    """Post-commit, best effort: the account hears it on the channels its owner chose for security.device_enrolled
    (the catalog's type for a device joining; security notices send no mail by default, the maintainer's call)."""
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify
        _aio.create_task(notify("security.device_enrolled", [int(dev_id)], title=title, message=message,
                                tags="iphone", priority="high", click="/ui/#/pocket/approvals"))
    except Exception:  # noqa: BLE001 — a notice never undoes the change it reports
        logger.debug("[DEVICE-ENROL] notice skipped for dev %s", dev_id, exc_info=True)


async def announce_device_challenge(dev_id: int, challenge_id: str) -> None:
    """Light the enrolled phones (the same cue and push a member's vote uses). Call AFTER the commit."""
    from agentvault_registry.services.governance_presence import announce_challenge
    await announce_challenge(int(dev_id), challenge_id, action_type=CONFIRM_ACTION,
                             title="A new device asks to be added",
                             message="Approve it only if you are adding a device yourself, with the code it shows.")


# ── removal ─────────────────────────────────────────────────────────────────────────────────────

def holds_live_credential(row: Any) -> bool:
    """A device row whose credential still answers presence (WebAuthn or the legacy signing key)."""
    return bool(row is not None and getattr(row, "key_revoked_at", None) is None
                and (getattr(row, "webauthn_public_key", None) or getattr(row, "pubkey_jwk", None)))


async def removal_step_up(db: AsyncSession, dev: Any, row: Any, *, totp_code: Optional[str],
                          challenge_id: Optional[str]) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
    """The account's second factor before a live credential goes (stepup.require: an enrolled device or a code; an
    account with no factor at all has nothing a removal could reopen). Returns (approved, 428 body, how): `how` is
    'device' only for an enrolled device's fingerprint (`webauthn_uv`), and only such a removal happens at once; a code,
    a challenge answered with one, or an account with no factor to give is anything else, and that removal waits
    (V0683 83-DW, services.device_removal)."""
    # V0683 83-DW: the prompt is matched like a new device's: its code (`code`, shown here and stripped from the pending
    # list) is typed on the approving device. Asking again answers with the prompt already waiting, and the prompts an
    # account receives are capped per hour.
    async def _cap() -> None:
        await prompt_cap(db, dev, REMOVE_ACTION)
    ok, payload, how = await stepup.require_how(
        db, dev, action_type=REMOVE_ACTION, action_ref=f"device:{row.id}",
        facts={
            "action": "Remove a device's signing key",
            "device": getattr(row, "label", None) or f"device {row.id}",
            "code": new_match_code(),
            "consequence": "That device stops confirming actions for you. Approve only if you asked this removal "
                           "yourself: type the code the screen that asked it shows.",
            "when": "At once when an enrolled device confirms it; 24 hours after a code confirms it.",
        },
        totp_code=totp_code, challenge_id=challenge_id, reuse_pending=True, before_mint=_cap)
    if ok:
        return True, None, ("device" if how == "webauthn_uv" else (how or "none"))
    code = ((payload or {}).get("facts") or {}).get("code") or ""
    return False, {
        "error": "step_up_required",
        "message": (f"Confirm this on an enrolled device (Pocket, Approvals) and type the code {code} shown here: it is "
                    "removed at once. Or send a current authenticator code: the removal then waits 24 hours, and your "
                    "enrolled devices are told at once and can cancel it."),
        "step_up": payload,
    }, None


def local_target() -> str:
    """The target of a credential-only row (rail 'local', never a push rail): what a push row becomes when its push
    subscription goes but its credential stays."""
    return f"device:{secrets.token_hex(8)}"


LIVE_CREDENTIAL_SQL = "(webauthn_public_key IS NOT NULL OR pubkey_jwk IS NOT NULL) AND key_revoked_at IS NULL"


async def drop_push_keep_credential(db: AsyncSession, row_id: int) -> bool:
    """A push subscription that ends (unsubscribed, or gone at the push service) takes only the push half of its row:
    a row that also holds a live credential becomes a credential-only row. True when the credential was kept."""
    res = await db.execute(text(
        "UPDATE device_push_registrations SET rail = 'local', target = :t, p256dh = NULL, auth = NULL "
        f"WHERE id = :i AND {LIVE_CREDENTIAL_SQL} RETURNING id"), {"t": local_target(), "i": row_id})
    if res.first() is not None:
        return True
    await db.execute(text(f"DELETE FROM device_push_registrations WHERE id = :i AND NOT ({LIVE_CREDENTIAL_SQL})"),
                     {"i": row_id})
    return False
