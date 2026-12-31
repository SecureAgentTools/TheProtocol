"""§MCPTEST30 (V0636): the admin developer tools on the run's own developers, and the flare tools on their agents
(agentvault2-aa; step 2 of sessionlogs2026/BACKLOG_2026-10-19_MCP_REFUSAL_ONLY_PASSES.md).

On V0635 each admin tool here passed on one refusal: 404 "Developer 999999 not found". Here every tool does its job
on a developer this run registered for it, through the admin bridge, with a read that shows the effect:

  verification   forceEmailVerify on an account the registration left unverified (is_verified afterwards); where
                 the target verifies at registration (every sandbox), V0662 (gwo_fe22d7e8, his seq 3182: "an
                 unverified account", made on the sandbox only) sets the run's own throwaway unverified through the
                 target's database first, only where the target itself states "sandbox"; elsewhere the row says why
  flags          updateDeveloperAdminFlags with the one flag that grants nothing (agents_unlisted_by_default): on,
                 read, off again, read
  API keys       revokeDeveloperApiKeys: the developer's own key works before and is refused after
  2FA            disableDeveloper2FA on an account that enabled 2FA with a real code: getMy2FAStatus reads it off
  password       forceDeveloperPasswordReset: a reset token stored for a day, which sets a new password once: the new
                 one signs in and the old one does not (90-MW; the token stays in the process, in no row or log)
  provisioning   giftProvisioning (one month: the stored months grow by one, the unlock reaches 30 days ahead),
                 reconcileFiatProvisioning (an account with no purchase reconciles none: the months stay, read back)
  suspension     suspendDeveloper (the developer's token is refused afterwards), reinstateDeveloper (a fresh login
                 works again)
  deletion       softDeleteDeveloper last: deleted_at set, the login refused
  invite codes   generateInviteCodes makes one code with the run's note (V0637: the measured row, where the phase-6
                 sweep used to make a code of its own and leave it unused, with no note and no expiry),
                 revokeInviteCode revokes it, then refused as gone

The flare lifecycle grants a developer of the run an encirclement-class tier (grantFiatFlare), and that developer
equips it on its first agent (equipFlare), sets its variant and overlay there (setFlareVariant, setFlareOverlay),
moves it to its second agent (moveFlare); revokeFiatFlare takes it back. Cosmetic only: nothing moves. Who may not
(90-MZ): a second developer of the run's own, with no flare, asks setFlareVariant, setFlareOverlay, unequipFlare and
setFlareCornerVariant (an earned badge) on the first agent: each refused 403 "You do not own this agent", and the agent
reads as it was (getAgentByDID). equipFlare and moveFlare ask "do you hold a flare" first, so a person without one never
reaches their owner check.

Not here: refundFiatPurchase, replayFiatPurchase and resendFiatMagicLink (a fiat purchase exists only after a Stripe
checkout and its webhook; the run makes none), tegTreasuryIssue (decision D9: no automated mint, so the tester
never mints).
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, by_another, effect, ensure_asked, effect_name, effect_unmeasured, lc, refusal_step, said, step,
)

ADMIN = "admin"
DEV_TOOLS = (
    "theprotocol_forceEmailVerify", "theprotocol_updateDeveloperAdminFlags", "theprotocol_revokeDeveloperApiKeys",
    "theprotocol_disableDeveloper2FA", "theprotocol_forceDeveloperPasswordReset", "theprotocol_giftProvisioning",
    "theprotocol_reconcileFiatProvisioning", "theprotocol_suspendDeveloper", "theprotocol_reinstateDeveloper",
    "theprotocol_softDeleteDeveloper", "theprotocol_revokeInviteCode", "theprotocol_generateInviteCodes",
)
FLARE_ADMIN = ("theprotocol_grantFiatFlare", "theprotocol_revokeFiatFlare")
FLARE_DEV = ("theprotocol_equipFlare", "theprotocol_setFlareVariant", "theprotocol_setFlareOverlay",
             "theprotocol_moveFlare")


async def _admin_read(bag: Any, parse: Any, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], str]:
    rpc_admin = getattr(bag, "rpc_admin", None)
    if rpc_admin is None:
        return False, {}, ""
    ok, body, code = await rpc_admin(tool, args, jwt=bag.developer_jwt, timeout=20)
    inner = parse(body) if isinstance(body, dict) else {}
    return bool(ok), inner if isinstance(inner, dict) else {}, str(code)


def _bug(outcomes: Dict[str, dict], tool: str, why: str, *, own: bool = False) -> None:
    name = tool if own else effect_name(tool)
    lc()._bugfind(outcomes, name, "3" if own else "admin_effect", f"{tool.replace('theprotocol_', '')}: {why}")


def _passed(outcomes: Dict[str, dict], tool: str) -> bool:
    row = outcomes.get(effect_name(tool))
    return bool(row and row.get("healthy"))


def _reads(key: str, *want: Any):
    def check(answer: Dict[str, Any]) -> Optional[str]:
        return None if answer.get(key) in want else f"the answer reads {key}={answer.get(key)!r}, not {list(want)}"
    return check


async def _dev_detail(bag: Any, parse: Any, dev_id: int) -> Tuple[bool, Dict[str, Any], str]:
    return await _admin_read(bag, parse, "theprotocol_getAdminDeveloperDetail", {"developer_id": dev_id})


async def _detail_shows(bag: Any, parse: Any, outcomes: Dict[str, dict], tool: str, dev_id: int, key: str,
                        want: Any = None, *, present: Optional[bool] = None) -> None:
    if not _passed(outcomes, tool):
        return
    ok, d, code = await _dev_detail(bag, parse, dev_id)
    if not ok:
        _bug(outcomes, tool, f"the developer's detail could not be read afterwards (HTTP {code})")
        return
    v = d.get(key)
    if present is not None:
        if bool(v) != present:
            _bug(outcomes, tool, f"the developer's detail reads {key}={v!r} afterwards")
    elif v != want:
        _bug(outcomes, tool, f"the developer's detail reads {key}={v!r} afterwards, not {want!r}")


async def _works(rpc: Any, parse: Any, token: str) -> bool:
    """Whether `token` (a developer JWT or API key) still opens the developer's own profile."""
    ok, body, _code = await rpc("theprotocol_getMyDeveloperProfile", {}, jwt=token, timeout=20)
    return bool(ok)


def _reserved_example_address(email: str) -> bool:
    """An address on the reserved example.com domain or one of its subdomains (RFC 2606): the runner mints its
    throwaways at `<name>@throwaway-pl.example.com` (test_flow_mcp_lifecycle._mint_throwaway_developer). V0666: this
    asked for `@example.com` alone, so no pair ever set the runner's own developer unverified."""
    domain = email.rpartition("@")[2].strip().lower() if "@" in email else ""
    return domain == "example.com" or domain.endswith(".example.com")


async def _unverified_own(rpc: Any, parse: Any, bag: Any, dev: Dict[str, Any], dev_id: int) -> Optional[str]:
    """V0662 (gwo_fe22d7e8; his seq 3182 allows "an unverified account", made on the sandbox only): None once the run's
    own throwaway developer reads unverified (as a registration that verifies by mail leaves it), else why not. Where
    the registration left it verified (every sandbox: REQUIRE_EMAIL_VERIFICATION=false), the flag is cleared through
    the target's own database, only where the target itself states "sandbox", and only on this developer (its id, its
    reserved example.com address and the `mcp-throwaway-` name the runner gave it)."""
    ok, d, code = await _dev_detail(bag, parse, dev_id)
    if not ok:
        return f"the run's own developer's detail could not be read (HTTP {code})"
    if d.get("is_verified") is False:
        return None
    from agentvault_registry.api_tests.contracts.earned_agent_public import _db_write, _d, sandbox_stated
    okc, body, codec = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(okc), codec, _d(parse(body)) if okc else None)
    if not staged:
        return ("this target verifies an account when it registers, and an unverified one is made only where the "
                f"target itself states 'sandbox': {why}")
    email = str(dev.get("email") or "")
    if not _reserved_example_address(email):
        return "the run's own developer carries no reserved example.com address, so it is not set unverified"
    n, why = await _db_write(bag, "UPDATE developers SET is_verified = false WHERE id = :id AND email = :email "
                                  "AND name LIKE 'mcp-throwaway-%' AND is_verified = true",
                             {"id": dev_id, "email": email})
    if why or n != 1:
        return f"the run's own developer could not be set unverified ({why or f'{n} rows changed'})"
    ok, d, code = await _dev_detail(bag, parse, dev_id)
    return None if ok and d.get("is_verified") is False else "the developer still reads verified after the write"


_RESET_SQL = "SELECT password_reset_token FROM developers WHERE id = :i"
_RESET_HOURS_SQL = ("SELECT round(extract(epoch FROM (password_reset_token_expires - now())) / 3600.0, 1) FROM developers "
                    "WHERE id = :i")
_MONTHS_SQL = "SELECT coalesce(provisioning_months_total, 0) FROM developers WHERE id = :i"
_UNLOCKED_DAYS_SQL = ("SELECT round(extract(epoch FROM (provisioning_unlocked_until - now())) / 86400.0, 1) FROM developers "
                      "WHERE id = :i")


async def _forced_reset(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], t: Throwaways, dev: Dict[str, Any],
                        dev_id: int) -> None:
    """forceDeveloperPasswordReset (90-MW): the developer holds a reset token afterwards, for a day, and that token sets a
    new password once: the new one signs in, the old one no longer does. The token stays inside this function: it is in
    no row, no log and no answer; the row says only what signs in."""
    tool = "theprotocol_forceDeveloperPasswordReset"
    ok, _ans = await effect(bag, parse, tool, {"developer_id": dev_id}, outcomes, check=_reads("status", "reset_token_issued"))
    if not ok:
        return
    m = lc()
    token, why = await m._target_db(bag, _RESET_SQL, {"i": dev_id})
    hours, _why = await m._target_db(bag, _RESET_HOURS_SQL, {"i": dev_id})
    if why:
        return effect_unmeasured(outcomes, tool, f"the developer's reset token could not be read back ({why})")
    if not token:
        return _bug(outcomes, tool, "it answered reset_token_issued and the developer holds no reset token")
    if hours is None or not 23.0 <= float(hours) <= 24.1:
        return _bug(outcomes, tool, f"the reset token is good for {hours!r} hours, not a day")
    login = getattr(bag, "dev_login", None)
    if login is None or not dev.get("email") or not dev.get("password"):
        return effect_unmeasured(outcomes, tool, "a reset token is stored for a day, and this flow cannot sign in to show "
                                                 "what it sets")
    old, new = dev["password"], m._fresh_password(avoid=dev["password"])
    took, body, code = await rpc("theprotocol_authResetPassword", {"token": str(token), "new_password": new},
                                 jwt=bag.developer_jwt, timeout=30)
    token = None
    answer = parse(body) if isinstance(body, dict) else {}
    if not took or not isinstance(answer, dict) or answer.get("error"):
        return _bug(outcomes, tool, f"the reset token it stored does not set a password (HTTP {code})")
    dev["password"] = new
    c_new, _t1 = await login(dev["email"], new)
    c_old, _t2 = await login(dev["email"], old)
    if not str(c_new).startswith("2") or str(c_old).startswith("2"):
        return _bug(outcomes, tool, f"after the reset with its token the new password signs in with {c_new}, the old "
                                    f"one with {c_old}")
    if not await t.relogin(dev):            # the reset ended the developer's sessions: the later steps need a live token
        _bug(outcomes, tool, "after the reset the developer could not sign in again for the next steps")


async def _provisioning(bag: Any, parse: Any, outcomes: Dict[str, dict], dev_id: int) -> None:
    """giftProvisioning one month: the developer's stored months grow by one and its unlock reaches about 30 days ahead.
    reconcileFiatProvisioning then adds nothing to an account without a purchase: its answer and the stored months agree,
    and they did not grow (90-MW)."""
    m = lc()
    tool = "theprotocol_giftProvisioning"
    before, why = await m._target_db(bag, _MONTHS_SQL, {"i": dev_id})
    ok, ans = await effect(bag, parse, tool, {"developer_id": dev_id, "months": 1,
                                              "reason": "MCP tester: its own developer"}, outcomes,
                           check=lambda a: None if a.get("developer_id") == dev_id
                           else f"the answer names developer {a.get('developer_id')!r}")
    if not ok and "mainframe-only" in said(ans).lower():
        effect_unmeasured(outcomes, tool, "this target is no mainframe: provisioning is gifted only on one")
    elif ok:
        after, why_after = await m._target_db(bag, _MONTHS_SQL, {"i": dev_id})
        days, _w = await m._target_db(bag, _UNLOCKED_DAYS_SQL, {"i": dev_id})
        if why or why_after:
            effect_unmeasured(outcomes, tool, f"the developer's months could not be read around the gift ({why or why_after})")
        elif int(after) != int(before) + 1:
            _bug(outcomes, tool, f"it answered 2xx and the developer's months read {after!r}, not {int(before) + 1}")
        elif days is None or not 29.0 <= float(days) <= 30.1:
            _bug(outcomes, tool, f"after one month gifted the developer's unlock reaches {days!r} days ahead, not 30")
    tool = "theprotocol_reconcileFiatProvisioning"
    before, why = await m._target_db(bag, _MONTHS_SQL, {"i": dev_id})
    ok, ans = await effect(bag, parse, tool, {"developer_id": dev_id}, outcomes,
                           check=lambda a: None if a.get("developer_id", dev_id) == dev_id
                           else f"the answer names developer {a.get('developer_id')!r}")
    if ok:
        after, why_after = await m._target_db(bag, _MONTHS_SQL, {"i": dev_id})
        if why or why_after:
            effect_unmeasured(outcomes, tool, f"the developer's months could not be read around it ({why or why_after})")
        elif int(after) != int(before) or str(ans.get("months_total", after)) != str(after) or ans.get("months_added", 0):
            _bug(outcomes, tool, f"an account without a purchase: the months read {before!r} before and {after!r} after, the "
                                 f"answer says {ans.get('months_added')!r} added and {ans.get('months_total')!r} in all")


async def lifecycle_earn_developer_admin(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The admin developer tools, each on a developer of this run's own (the module docstring)."""
    if getattr(bag, "rpc_admin", None) is None:
        for tool in DEV_TOOLS:
            effect_unmeasured(outcomes, tool, "this flow carries no admin bridge (bag.rpc_admin)")
        return
    t = Throwaways(rpc, parse, bag, "developer-admin")
    try:
        await _developer_steps(rpc, parse, bag, outcomes, t)
    except Exception as e:                                             # noqa: BLE001
        for tool in DEV_TOOLS:
            if effect_name(tool) not in outcomes:
                effect_unmeasured(outcomes, tool, f"the lifecycle raised {type(e).__name__}: {str(e)[:160]} before it "
                                                  f"reached this tool")
    finally:
        await t.close()


async def _developer_steps(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], t: Throwaways) -> None:
    await _invite_code(bag, parse, outcomes)
    dev = await t.developer("developer-admin", verify=False)
    if not dev.get("access_token"):
        for tool in DEV_TOOLS:
            if effect_name(tool) not in outcomes:
                effect_unmeasured(outcomes, tool, f"no developer of the run's own could be made: {dev.get('why')}")
        return
    dev_id = int(dev["developer_id"])

    # ── verification ─────────────────────────────────────────────────────────────────────────────────────────────
    tool = "theprotocol_forceEmailVerify"
    why_not = await _unverified_own(rpc, parse, bag, dev, dev_id)
    if why_not:
        effect_unmeasured(outcomes, tool, why_not)
    else:
        ok, ans = await effect(bag, parse, tool, {"developer_id": dev_id}, outcomes,
                               check=_reads("status", "verified"))
        if not ok and "already verified" in said(ans).lower():
            effect_unmeasured(outcomes, tool, "the run's own developer read verified when it was asked to verify it")
        await _detail_shows(bag, parse, outcomes, tool, dev_id, "is_verified", True)

    # ── the one flag that grants nothing ─────────────────────────────────────────────────────────────────────────
    tool = "theprotocol_updateDeveloperAdminFlags"
    await effect(bag, parse, tool, {"developer_id": dev_id, "admin_flags": {"agents_unlisted_by_default": True}},
                 outcomes, check=_reads("agents_unlisted_by_default", True))
    await _detail_shows(bag, parse, outcomes, tool, dev_id, "agents_unlisted_by_default", True)
    ok_off, off, _c = await _admin_read(bag, parse, tool, {"developer_id": dev_id,
                                                           "admin_flags": {"agents_unlisted_by_default": False}})
    if _passed(outcomes, tool) and not (ok_off and off.get("agents_unlisted_by_default") is False):
        _bug(outcomes, tool, f"the flag could not be turned off again (it reads {off.get('agents_unlisted_by_default')!r})")

    # ── the developer's own API key, revoked ─────────────────────────────────────────────────────────────────────
    tool = "theprotocol_revokeDeveloperApiKeys"
    okk, body, codek = await rpc("theprotocol_createApiKey", {"key_name": "mcp-fixture-revoke"}, jwt=dev["access_token"],
                                 timeout=20)
    made = parse(body) if isinstance(body, dict) else {}
    key = (made.get("plain_api_key") or made.get("api_key")) if okk and isinstance(made, dict) else None
    if not key:
        effect_unmeasured(outcomes, tool, f"the run's own developer could not make an API key (HTTP {codek})")
    else:
        if not await _works(rpc, parse, key):
            effect_unmeasured(outcomes, tool, "the developer's new API key opened nothing before it was revoked, so "
                                              "its refusal afterwards would prove nothing")
        else:
            await effect(bag, parse, tool, {"developer_id": dev_id}, outcomes)
            if _passed(outcomes, tool) and await _works(rpc, parse, key):
                _bug(outcomes, tool, "the developer's API key still opens its profile after the revoke")

    # ── 2FA, enabled with a real code, disabled by the administrator ─────────────────────────────────────────────
    await _two_factor(rpc, parse, bag, outcomes, dev, dev_id)

    # ── password reset, provisioning ─────────────────────────────────────────────────────────────────────────────
    await _forced_reset(rpc, parse, bag, outcomes, t, dev, dev_id)
    await _provisioning(bag, parse, outcomes, dev_id)

    # ── suspension: the token refused; reinstatement: a fresh login works ───────────────────────────────────────
    tool = "theprotocol_suspendDeveloper"
    await effect(bag, parse, tool, {"developer_id": dev_id, "reason": "MCP tester: its own developer"}, outcomes,
                 check=_reads("status", "suspended"))
    await _detail_shows(bag, parse, outcomes, tool, dev_id, "is_suspended", True)
    if _passed(outcomes, tool) and await _works(rpc, parse, dev["access_token"]):
        _bug(outcomes, tool, "the developer's token still opens its profile after the suspension")
    tool = "theprotocol_reinstateDeveloper"
    await effect(bag, parse, tool, {"developer_id": dev_id}, outcomes,
                 check=lambda a: None if a.get("developer_id", dev_id) == dev_id and a.get("status") != "suspended"
                 else f"the answer reads status={a.get('status')!r}")
    await _detail_shows(bag, parse, outcomes, tool, dev_id, "is_suspended", False)
    if _passed(outcomes, tool):
        fresh = await t.relogin(dev)
        if not fresh or not await _works(rpc, parse, fresh):
            _bug(outcomes, tool, "the reinstated developer cannot log in and open its profile")

    # ── deletion, last ───────────────────────────────────────────────────────────────────────────────────────────
    tool = "theprotocol_softDeleteDeveloper"
    await refusal_step(bag.rpc_admin, parse, tool, ADMIN,
                       {"developer_id": dev_id, "reason": "MCP tester: a confirmation for another address",
                        "confirm_email": "mcp-fixture-not-the-address@throwaway-pl.example.com"},
                       bag.developer_jwt, outcomes, "with a confirmation naming another address", codes=(400,),
                       text="confirm_email")
    ok, _ = await effect(bag, parse, tool, {"developer_id": dev_id, "reason": "MCP tester: its own developer, removed",
                                            "confirm_email": dev["email"]}, outcomes,
                         check=_reads("status", "deleted"))
    await _detail_shows(bag, parse, outcomes, tool, dev_id, "deleted_at", present=True)
    if ok:
        t.forget_developer(dev["email"])
        if await t.relogin(dev):
            _bug(outcomes, tool, "the deleted developer can still log in")


async def _two_factor(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], dev: Dict[str, Any],
                      dev_id: int) -> None:
    tool = "theprotocol_disableDeveloper2FA"
    jwt = dev["access_token"]
    ok, body, code = await rpc("theprotocol_setup2FA", {"password": dev["password"]}, jwt=jwt, timeout=20)
    r = parse(body) if isinstance(body, dict) else {}
    secret = (r.get("secret_raw") or r.get("secret") or "") if ok and isinstance(r, dict) else ""
    if not secret:
        effect_unmeasured(outcomes, tool, f"the run's own developer could not set up 2FA (HTTP {code})")
        return
    ok, body, code = await rpc("theprotocol_verify2FA", {"code": lc().totp_code(secret)}, jwt=jwt, timeout=20)
    okst, st, _c = await _status(rpc, parse, jwt)
    if not (ok and okst and st.get("enabled") is True):
        effect_unmeasured(outcomes, tool, f"the run's own developer could not enable 2FA (HTTP {code}); there is "
                                          f"nothing to disable")
        return
    await effect(bag, parse, tool, {"developer_id": dev_id, "reason": "MCP tester: its own developer"}, outcomes,
                 check=_reads("status", "2fa_disabled"))
    if _passed(outcomes, tool):
        okst, st, _c = await _status(rpc, parse, jwt)
        if not okst or st.get("enabled") is not False:
            _bug(outcomes, tool, f"getMy2FAStatus reads {st.get('enabled')!r} after the administrator disabled 2FA")


async def _status(rpc: Any, parse: Any, jwt: str) -> Tuple[bool, Dict[str, Any], str]:
    ok, body, code = await rpc("theprotocol_getMy2FAStatus", {}, jwt=jwt, timeout=20)
    inner = parse(body) if isinstance(body, dict) else {}
    return bool(ok), inner if isinstance(inner, dict) else {}, str(code)


CODE_STAND_IN = "<invite code>"


def _without_codes(v: Any, codes: List[str]) -> Any:
    """89-MT5: an invitation's code never stays in a row, wherever an answer or a refusal repeats it."""
    if isinstance(v, str):
        for code in codes:
            v = v.replace(code, CODE_STAND_IN)
        return v
    if isinstance(v, dict):
        return {k: _without_codes(x, codes) for k, x in v.items()}
    if isinstance(v, list):
        return [_without_codes(x, codes) for x in v]
    return v


def _new_invite_fault(a: Dict[str, Any], note: str) -> Optional[str]:
    """One single-use code with the run's note, unused, granting nothing: what was asked for and no more."""
    codes = a.get("codes") if isinstance(a.get("codes"), list) else []
    if len(codes) != 1 or a.get("count") != 1 or not isinstance(codes[0], dict) or not codes[0].get("code"):
        return f"the answer carries {len(codes)} codes and count={a.get('count')!r}, not the one asked for"
    want = {"note": note, "status": "active", "use_count": 0, "max_uses": 1, "grants_admin": False, "admin_flags": []}
    wrong = [f"{k}={codes[0].get(k)!r} (expected {v!r})" for k, v in want.items() if codes[0].get(k) != v]
    return f"the new code reads {', '.join(wrong)}" if wrong else None


async def _listed_as(bag: Any, parse: Any, code: str) -> Optional[List[Dict[str, Any]]]:
    """The list's entries for this code; None when the list cannot be read. It is newest first, so a code made a
    moment ago stands on its first page."""
    ok, ans, _status = await _admin_read(bag, parse, "theprotocol_getInviteCodes", {"limit": 500})
    rows = ans.get("invite_codes") if ok else None
    if not isinstance(rows, list):
        return None
    return [r for r in rows if isinstance(r, dict) and r.get("code") == code]


async def _invite_code(bag: Any, parse: Any, outcomes: Dict[str, dict]) -> None:
    make, tool = "theprotocol_generateInviteCodes", "theprotocol_revokeInviteCode"
    note = "MCP tester: generated to be revoked"
    ok, ans = await effect(bag, parse, make, {"count": 1, "note": note}, outcomes,
                           check=lambda a: _new_invite_fault(a, note))
    entries = ans.get("codes") if isinstance(ans, dict) and isinstance(ans.get("codes"), list) else []
    values = [v for v in ((e.get("code") if isinstance(e, dict) else e) for e in entries) if isinstance(v, str) and v]
    row = outcomes.get(effect_name(make))
    if row is not None and row.get("result_excerpt"):
        row["result_excerpt"] = lc().result_excerpt(ans, shape_only=True)      # the shape, also when the row fails
    if not values:
        effect_unmeasured(outcomes, tool, "no invite code of the run's own could be generated")
        return
    value = values[0]
    try:
        if _passed(outcomes, make):
            listed = await _listed_as(bag, parse, value)
            if listed is None:
                _bug(outcomes, make, "the list of invite codes could not be read after one was made")
            elif len(listed) != 1 or listed[0].get("status") != "active" or listed[0].get("note") != note:
                _bug(outcomes, make, f"the list holds the new code {len(listed)} times" + (
                    f", reading status={listed[0].get('status')!r} note={listed[0].get('note')!r}" if listed else ""))
        ok, _ = await effect(bag, parse, tool, {"code": value}, outcomes)
        if ok:
            listed = await _listed_as(bag, parse, value)
            if listed is None:
                _bug(outcomes, tool, "the list of invite codes could not be read after the revoke")
            elif listed:
                _bug(outcomes, tool, "the revoked code is still listed")
            await refusal_step(bag.rpc_admin, parse, tool, ADMIN, {"code": value}, bag.developer_jwt, outcomes,
                               "a code already revoked", codes=(404,), text="not found")
    finally:
        for extra in values[1:]:                        # more than the one asked for is red above, and cleared here
            await bag.rpc_admin(tool, {"code": extra}, jwt=bag.developer_jwt, timeout=20)
        for name, kept in list(outcomes.items()):
            outcomes[name] = _without_codes(kept, values)


async def lifecycle_earn_flare(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """grantFiatFlare -> equipFlare -> setFlareVariant -> setFlareOverlay -> moveFlare -> revokeFiatFlare, on a
    developer of this run's own and its two agents (the module docstring)."""
    if getattr(bag, "rpc_admin", None) is None:
        for tool in FLARE_ADMIN:
            effect_unmeasured(outcomes, tool, "this flow carries no admin bridge (bag.rpc_admin)")
        ensure_asked(outcomes, FLARE_WHO)
        return
    t = Throwaways(rpc, parse, bag, "flare")
    try:
        await _flare_steps(rpc, parse, bag, outcomes, t)
    except Exception as e:                                             # noqa: BLE001
        why = f"the lifecycle raised {type(e).__name__}: {str(e)[:160]} before it reached this tool"
        for tool in FLARE_ADMIN:
            if effect_name(tool) not in outcomes:
                effect_unmeasured(outcomes, tool, why)
        for tool in FLARE_DEV:
            outcomes.setdefault(tool, lc()._not_measured(tool, "3", f"NOT MEASURED: {why}"))
    finally:
        ensure_asked(outcomes, FLARE_WHO)
        await t.close()


async def _flare_steps(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], t: Throwaways) -> None:
    dev = await t.developer("flare")
    a1 = await t.agent(dev, "a")
    a2 = await t.agent(dev, "b")
    if a1.get("why") or a2.get("why"):
        why = a1.get("why") or a2.get("why")
        for tool in FLARE_ADMIN:
            effect_unmeasured(outcomes, tool, f"no developer and two agents of the run's own: {why}")
        for tool in FLARE_DEV:
            outcomes[tool] = lc()._not_measured(tool, "3", f"NOT MEASURED: no agents of the run's own: {why}")
        return
    dev_id, jwt = int(dev["developer_id"]), dev["access_token"]
    other = await t.developer("flare-other", verify=False)          # 90-MZ: holds no flare, owns no agent of the run's

    async def reads(field: str) -> Tuple[bool, Any]:
        """The first agent's `field` as anyone reads it (getAgentByDID): (read, value)."""
        okr, body, _c = await rpc("theprotocol_getAgentByDID", {"did": a1["did"]}, jwt=jwt, timeout=20)
        got = parse(body) if isinstance(body, dict) else {}
        return (True, got[field]) if okr and isinstance(got, dict) and field in got else (False, None)

    async def asks(tool_o: str, args: Dict[str, Any], field: str) -> None:
        """90-MZ: the other developer asks `tool_o` on the first agent; `field` reads as it did right before."""
        was = await reads(field)

        async def kept() -> Optional[bool]:
            now = await reads(field)
            return None if not (was[0] and now[0]) else now[1] == was[1]
        await by_another(rpc, parse, outcomes, tool_o, args, other, MAY_NOT, NOT_YOURS, kept)
    tool = "theprotocol_grantFiatFlare"
    ok, _ = await effect(bag, parse, tool, {"developer_id": dev_id, "flare_tier": "shadow_chancellor"}, outcomes,
                         check=_reads("flare_tier", "shadow_chancellor"))
    if not ok:
        for t2 in FLARE_DEV:
            outcomes[t2] = lc()._not_measured(t2, "3", "NOT MEASURED: the developer of the run's own holds no flare "
                                                       "(grantFiatFlare did not grant one)")
        effect_unmeasured(outcomes, "theprotocol_revokeFiatFlare", "no flare was granted, so none could be revoked")
        return
    await step(rpc, parse, "theprotocol_getDeveloperFlare", "1", {"developer_id": dev_id}, jwt, outcomes,
               record_as_separate=False, verify_against=effect_name(tool),
               verify_against_check=lambda a: None if a.get("flare_tier") == "shadow_chancellor"
               else f"getDeveloperFlare reads flare_tier={a.get('flare_tier')!r}")
    ok, _ = await step(rpc, parse, "theprotocol_equipFlare", "3",
                       {"slot": "encirclement", "agent_did": a1["did"], "variant": "sauron"}, jwt, outcomes)
    # 90-MX: a variant the equip did not already set ('sauron' is its default, so setting it changed nothing to read)
    await asks("theprotocol_setFlareVariant", {"agent_did": a1["did"], "variant": FLARE_VARIANT}, "flare_encirclement_variant")
    await step(rpc, parse, "theprotocol_setFlareVariant", "3", {"agent_did": a1["did"], "variant": FLARE_VARIANT}, jwt,
               outcomes)
    v = outcomes.get("theprotocol_setFlareVariant") or {}
    if v.get("healthy") and (v.get("result_excerpt") or {}).get("flare_encirclement_variant") not in (None, FLARE_VARIANT):
        _bug(outcomes, "theprotocol_setFlareVariant", "the answer names another variant", own=True)
    await asks("theprotocol_setFlareOverlay", {"agent_did": a1["did"], "overlay": FLARE_OVERLAY}, "flare_encirclement_overlay")
    await step(rpc, parse, "theprotocol_setFlareOverlay", "3", {"agent_did": a1["did"], "overlay": FLARE_OVERLAY}, jwt,
               outcomes)
    o = outcomes.get("theprotocol_setFlareOverlay") or {}
    if o.get("healthy") and (o.get("result_excerpt") or {}).get("flare_encirclement_overlay") not in (None, FLARE_OVERLAY):
        _bug(outcomes, "theprotocol_setFlareOverlay", "the answer names another overlay", own=True)
    # 90-MX: the agent as anyone reads it (getAgentByDID) carries both, before the flare moves on (the agent's own value wins
    # over the developer's there, and the run's developer set neither)
    for t_set, field, want in (("theprotocol_setFlareVariant", "flare_encirclement_variant", FLARE_VARIANT),
                               ("theprotocol_setFlareOverlay", "flare_encirclement_overlay", FLARE_OVERLAY)):
        if (outcomes.get(t_set) or {}).get("healthy"):
            await step(rpc, parse, "theprotocol_getAgentByDID", "1", {"did": a1["did"]}, jwt, outcomes,
                       record_as_separate=False, verify_against=t_set, verify_against_check=_agent_reads(field, want))
    # 90-MZ: the two whose own rows live in mcp_lifecycles.lifecycle_flare; an unequip would clear the variant
    await asks("theprotocol_unequipFlare", {"agent_did": a1["did"], "slot": "encirclement"}, "flare_encirclement_variant")
    await asks("theprotocol_setFlareCornerVariant", {"agent_did": a1["did"], "variant": EARNED_CORNER}, "flare_corner_variant")
    ok, ans = await step(rpc, parse, "theprotocol_moveFlare", "3", {"agent_did": a2["did"]}, jwt, outcomes)
    if ok and ans.get("moved_to_did") != a2["did"]:
        _bug(outcomes, "theprotocol_moveFlare", f"the answer moves it to {ans.get('moved_to_did')!r}", own=True)
    if ok:
        await step(rpc, parse, "theprotocol_getAgentFlare", "1", {"did": a2["did"]}, jwt, outcomes,
                   record_as_separate=False, verify_against="theprotocol_moveFlare",
                   verify_against_check=lambda a: None if a.get("flare_tier") == "shadow_chancellor"
                   else f"getAgentFlare reads the second agent's tier as {a.get('flare_tier')!r} after the move")
    tool = "theprotocol_revokeFiatFlare"
    ok, _ = await effect(bag, parse, tool, {"developer_id": dev_id}, outcomes,
                         check=lambda a: None if a.get("status") != "no_flare_to_revoke" else "it found no flare")
    if ok:
        await step(rpc, parse, "theprotocol_getDeveloperFlare", "1", {"developer_id": dev_id}, jwt, outcomes,
                   record_as_separate=False, verify_against=effect_name(tool),
                   verify_against_check=lambda a: None if not a.get("flare_tier")
                   else f"getDeveloperFlare still reads flare_tier={a.get('flare_tier')!r}")


FLARE_VARIANT, FLARE_OVERLAY = "goth", "glitch"
FLARE_WHO = ("theprotocol_setFlareVariant", "theprotocol_setFlareOverlay", "theprotocol_unequipFlare",
             "theprotocol_setFlareCornerVariant")
NOT_YOURS = "You do not own this agent"     # 90-MZ: routers/fiat_onramp.py, every per-agent flare write, 403
EARNED_CORNER = "initiate"                  # core/registry_identity.EARNED_CORNERS: reaches the owner check without an admin flag


def _agent_reads(field: str, want: str):
    def _check(a: dict) -> Optional[str]:
        return None if a.get(field) == want else f"getAgentByDID reads {field}={a.get(field)!r}, not {want!r}"
    return _check


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_developer_admin", "makes": True, "runner": lifecycle_earn_developer_admin, "needs": ("target_db",)},
    {"name": "earn_flare", "makes": True, "runner": lifecycle_earn_flare},
]
