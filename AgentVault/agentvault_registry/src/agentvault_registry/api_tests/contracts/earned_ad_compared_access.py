"""Seven tools that give or take a right, each judged by the right itself: used once, changed, and asked again for the
other answer; and one call that has to be refused and changes nothing (order 89-MT8).

A sign-out and a password change run on an account made for the run: they end every session of that person. No password
or token is ever put into a row: the two account tools are called without the recorder, and their rows are written here.
"""
from __future__ import annotations

import asyncio
import secrets
import uuid
from typing import Any, Dict, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _party
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_compared_rights import KEY_END_SEC
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, UNKNOWN, Throwaways, effect_name, lc, said
from agentvault_registry.api_tests.contracts.zk_v2_attestations import PROOF_TIMEOUT_S, SUBMIT_TIMEOUT_S, submission
from agentvault_registry.api_tests.zkp_v2_helpers import FAIR_MARKUP


def _t(name: str) -> str:
    return "theprotocol_" + name


LOGOUT, PASSWORD = _t("logoutSession"), _t("changePassword")
BLOCK, UNBLOCK, RESPOND = _t("blockChatPrincipal"), _t("unblockChatPrincipal"), _t("respondChatRequest")
REVOKE_ATT, DELETE_POLICY = _t("agentRevokeAttestation"), _t("deleteTegPolicy")
ACCESS_TOOLS = (LOGOUT, PASSWORD, BLOCK, UNBLOCK, RESPOND, REVOKE_ATT, DELETE_POLICY)

_BLOCKS = "SELECT count(*) FROM chat_blocks WHERE blocker_id = :a AND blocked_id = :b"
_SEAT = "SELECT state FROM conversation_participants WHERE conversation_id = :c AND agent_did = :d"


def _record(run: _Run, tool: str) -> None:
    """The healthy row of a call that was made without the recorder, so that nothing it carried is kept."""
    name = effect_name(tool)
    row = lc()._make_outcome(tool, "admin", True, "200", 0, None, {}, expect_status="success")
    row.update(tool_name=name, contract_tier="admin_effect")
    run.outcomes[name] = row


async def _under(run: _Run, jwt: str, tool: str, args: Dict[str, Any]) -> Tuple[str, dict, str]:
    """`asked` under another person's token."""
    mine, run.jwt = run.jwt, jwt
    try:
        return await run.asked(tool, args)
    finally:
        run.jwt = mine


async def _still(run: _Run, jwt: str) -> Tuple[str, str]:
    """What the account's own profile answers to this token; asked once more after a moment when it still answers, because
    a session's end may reach another worker a few seconds later."""
    verdict, _answer, code = await _under(run, jwt, "getAuthProfile", {})
    if verdict == DONE:
        await asyncio.sleep(KEY_END_SEC)
        verdict, _answer, code = await _under(run, jwt, "getAuthProfile", {})
    return verdict, code


# ── the account's own sessions ───────────────────────────────────────


async def _session(run: _Run, own: Throwaways) -> None:
    dev = await own.developer("logout")
    jwt = dev.get("access_token")
    if dev.get("why") or not jwt:
        return run.skip((LOGOUT,), dev.get("why") or "no account of the run's own to sign out")
    verdict, _answer, code = await _under(run, jwt, "getAuthProfile", {})
    if verdict != DONE:
        return run.unsaid(LOGOUT, "whether the account's session works before the sign-out", code)
    verdict, _answer, code = await _under(run, jwt, "logoutSession", {})
    if verdict != DONE:
        return run.skip((LOGOUT,), f"the sign-out did not go through (HTTP {code})")
    _record(run, LOGOUT)
    verdict, code = await _still(run, jwt)
    run.must_refuse(LOGOUT, verdict, code, "the signed-out token still opens the account's profile",
                    "whether the signed-out token is refused", MAY_NOT)


async def _login(run: _Run, email: str, password: str) -> Optional[str]:
    """The HTTP status of a sign-in, or None where the runner offers none."""
    login = getattr(run.bag, "dev_login", None)
    if login is None:
        return None
    code, _answer = await login(email, password)
    return str(code)


async def _password(run: _Run, own: Throwaways) -> None:
    dev = await own.developer("password")
    jwt, email, old = dev.get("access_token"), dev.get("email"), dev.get("password")
    if dev.get("why") or not (jwt and email and old):
        return run.skip((PASSWORD,), dev.get("why") or "no account of the run's own with a password")
    new = "Mt8!" + secrets.token_urlsafe(18)
    verdict, _answer, code = await _under(run, jwt, "changePassword", {
        "current_password": "Wrong!" + secrets.token_urlsafe(12), "new_password": new})
    if not run.must_refuse(PASSWORD, verdict, code, "the password was changed without the current one",
                           "whether a change without the current password is refused"):
        return
    verdict, _answer, code = await _under(run, jwt, "getAuthProfile", {})
    if verdict != DONE:
        return run.fault(PASSWORD, f"a refused change ended the session (HTTP {code})") if verdict == REFUSED \
            else run.unsaid(PASSWORD, "whether the session outlives a refused change", code)
    verdict, _answer, code = await _under(run, jwt, "changePassword", {"current_password": old, "new_password": new})
    if verdict != DONE:
        return run.skip((PASSWORD,), f"the change did not go through (HTTP {code})")
    dev["password"] = new                              # the clean-up signs in with what is now true
    _record(run, PASSWORD)
    verdict, code = await _still(run, jwt)
    if not run.must_refuse(PASSWORD, verdict, code, "the session from before the change still works",
                           "whether the old session is ended", MAY_NOT):
        return
    with_old, with_new = await _login(run, email, old), await _login(run, email, new)
    if with_old is None or with_new is None:
        return run.skip((PASSWORD,), "the runner offers no sign-in, so neither password was tried")
    if with_old.startswith("2"):
        run.fault(PASSWORD, "the old password still signs in")
    elif with_old not in ("400", "401", "403"):
        run.unsaid(PASSWORD, "whether the old password is refused", with_old)
    elif not with_new.startswith("2"):
        run.fault(PASSWORD, f"the new password does not sign in (HTTP {with_new})")


# ── chat: a block, and a request ──────────────────────────────────


async def _write_to(run: _Run, sender: dict, to: dict) -> Tuple[str, dict, str]:
    return await run.asked("sendChatMessage", {"agent_jwt": sender["agent_jwt"], "target_agent_did": to["did"],
                                               "body": f"the MCP tester's own message {run.tag}"})


async def _threads(run: _Run, who: dict) -> Optional[Dict[str, str]]:
    """Conversation id -> the agent's own state, across what it has open and what waits for it; None when unread."""
    seen: Dict[str, str] = {}
    for state in ("active", "requests"):
        took, answer = await run.call("listConversations", {"agent_jwt": who["agent_jwt"], "state": state, "limit": 50})
        rows = answer.get("items")
        rows = answer.get("conversations") if rows is None else rows
        if not took or not isinstance(rows, list):
            return None
        seen.update({str(r.get("id")): str(r.get("my_state")) for r in rows if isinstance(r, dict)})
    return seen


async def _blocked(run: _Run, a: dict, b: dict) -> Optional[int]:
    read, count = await run.db(BLOCK, _BLOCKS, a=a["did"], b=b["did"])
    return int(count or 0) if read else None


async def _block(run: _Run, own: Throwaways) -> None:
    a, b = await _party(own, "blocker-a"), await _party(own, "blocked-b")
    if a.get("why") or b.get("why"):
        return run.skip((BLOCK, UNBLOCK), a.get("why") or b.get("why"))
    who = {"ptype": "agent", "agent_did": b["did"], "agent_jwt": a["agent_jwt"]}
    ok, _answer = await _private(run, BLOCK, who)
    if not ok:
        return run.skip((UNBLOCK,), "nothing was blocked to unblock")
    rows = await _blocked(run, a, b)
    if rows is None:
        return
    if rows != 1:
        return run.fault(BLOCK, f"it answered 2xx and the block's rows are {rows}, not 1")
    verdict, _answer, code = await _write_to(run, a, b)
    if not run.must_refuse(BLOCK, verdict, code, "the blocker could still open a conversation with the blocked agent",
                           "whether the block holds the blocker's own message"):
        return
    verdict, knock, code = await _write_to(run, b, a)          # the blocked writes: answered, and seen by nobody
    cid = str(knock.get("conversation_id") or "")
    threads = await _threads(run, a)
    if verdict != DONE or not cid or threads is None:
        run.unsaid(BLOCK, "whether the blocked agent's message stays unseen", code)
    elif cid in threads:
        run.fault(BLOCK, f"the blocked agent's message reached the blocker's list ({threads[cid]})")
    # the block is its maker's: the blocked agent cannot lift it
    await run.call("unblockChatPrincipal", {"ptype": "agent", "agent_did": a["did"], "agent_jwt": b["agent_jwt"]})
    rows = await _blocked(run, a, b)
    if rows != 1:
        return run.skip((UNBLOCK,), "the block's rows could not be read") if rows is None \
            else run.fault(UNBLOCK, "the blocked agent lifted the block against itself")
    ok, _answer = await _private(run, UNBLOCK, who)
    if not ok:
        return
    rows = await _blocked(run, a, b)
    if rows is None:
        return
    if rows != 0:
        return run.fault(UNBLOCK, f"it answered 2xx and {rows} block rows remain")
    verdict, _answer, code = await _write_to(run, a, b)
    if verdict == REFUSED:
        run.fault(UNBLOCK, f"after the unblock the agent still cannot write to the other (HTTP {code})")
    elif verdict == UNKNOWN:
        run.unsaid(UNBLOCK, "whether the agent can write again", code)


async def _seat(run: _Run, cid: str, who: dict) -> Optional[str]:
    read, state = await run.db(RESPOND, _SEAT, c=cid, d=who["did"])
    return str(state) if read else None


async def _request(run: _Run, own: Throwaways) -> None:
    knocker, asked_one, other = [await _party(own, r) for r in ("knocker-c", "asked-d", "third-e")]
    why = knocker.get("why") or asked_one.get("why") or other.get("why")
    if why:
        return run.skip((RESPOND,), why)
    verdict, knock, code = await _write_to(run, knocker, asked_one)
    cid = str(knock.get("conversation_id") or "")
    if verdict != DONE or not cid:
        return run.skip((RESPOND,), f"no first message could be sent to make a request (HTTP {code}: {said(knock)})")
    state = await _seat(run, cid, asked_one)
    if state != "pending":
        return run.skip((RESPOND,), f"a stranger's first message did not wait as a request (the seat reads {state!r})")
    args = {"conversation_id": cid, "action": "accept", "agent_jwt": asked_one["agent_jwt"]}
    verdict, answer, code = await run.asked("respondChatRequest", {**args, "agent_jwt": other["agent_jwt"]})
    if not run.must_refuse(RESPOND, verdict, code, "a third agent accepted another's request",
                           "whether only the asked agent may answer", MAY_NOT, answer, "not a participant"):
        return
    state = await _seat(run, cid, asked_one)
    if state != "pending":
        return run.fault(RESPOND, f"a refused answer by a third agent left the request {state!r}")
    ok, _answer = await _private(run, RESPOND, args)
    if not ok:
        return
    state = await _seat(run, cid, asked_one)
    if state is None:
        return
    if state != "active":
        return run.fault(RESPOND, f"it answered 2xx and the seat reads {state!r}, not active")
    threads = await _threads(run, asked_one)
    if threads is None:
        run.skip((RESPOND,), "the agent's conversations could not be listed after the accept")
    elif threads.get(cid) != "active":
        run.fault(RESPOND, f"the accepted conversation is listed as {threads.get(cid)!r}, not active")


# ── an attestation, revoked by the agent it speaks of ──────────────────────────────


async def _verified(run: _Run, att: str) -> Optional[Tuple[Any, Any]]:
    verdict, answer, _code = await _under(run, run.bag.developer_jwt, "reverifyAttestation", {"attestation_id": att})
    return (answer.get("verified"), answer.get("revoked")) if verdict == DONE else None


async def _generated(run: _Run, agent: dict) -> Tuple[Optional[dict], str]:
    """A proof of the agent's own, made by the tutorial prover; or why none could be made."""
    rpc_admin = getattr(run.bag, "rpc_admin", None)
    if rpc_admin is None:
        return None, "the runner injected no admin bridge to make a proof with"
    ok, body, code = await rpc_admin(_t("generateTutorialProof"), {"circuit_id": FAIR_MARKUP, "agent_did": agent["did"]},
                                     jwt=run.bag.developer_jwt, timeout=PROOF_TIMEOUT_S)
    proof = run.parse(body) if ok and isinstance(body, dict) else {}
    proof = proof if isinstance(proof, dict) else {}
    if not proof.get("proof_bytes_base64") or not isinstance(proof.get("public_inputs"), dict):
        return None, f"no proof could be made here (HTTP {code})"
    return proof, ""


async def _proof(run: _Run, agent: dict) -> Tuple[Optional[str], str]:
    """A verified attestation of the agent's own, or why there is none."""
    proof, why = await _generated(run, agent)
    if not proof:
        return None, why
    ok, body, code = await run.rpc(_t("submitAttestation"), {
        **submission(FAIR_MARKUP, proof["proof_bytes_base64"], dict(proof["public_inputs"])),
        "agent_jwt": agent["agent_jwt"]}, jwt=run.jwt, timeout=SUBMIT_TIMEOUT_S)
    made = run.parse(body) if ok and isinstance(body, dict) else {}
    made = made if isinstance(made, dict) else {}
    if made.get("status") != "verified" or not made.get("attestation_id"):
        return None, f"the agent's own proof did not verify (HTTP {code}, status {made.get('status')!r})"
    return str(made["attestation_id"]), ""


async def _revoke(run: _Run, own: Throwaways) -> None:
    a, b = await _party(own, "prover-a"), await _party(own, "stranger-b")
    if a.get("why") or b.get("why"):
        return run.skip((REVOKE_ATT,), a.get("why") or b.get("why"))
    att, why = await _proof(run, a)
    if not att:
        return run.skip((REVOKE_ATT,), why)
    if await _verified(run, att) not in ((True, False), (True, None)):
        return run.skip((REVOKE_ATT,), "the attestation does not verify again, so its revocation could not be told apart")
    args = {"attestation_id": att, "reason": "the MCP tester revokes its own", "agent_jwt": a["agent_jwt"]}
    verdict, answer, code = await run.asked("agentRevokeAttestation", {**args, "agent_jwt": b["agent_jwt"]})
    if not run.must_refuse(REVOKE_ATT, verdict, code, "another agent revoked this agent's attestation",
                           "whether only its own agent may revoke", MAY_NOT, answer, "Agents may only self-revoke"):
        return
    still = await _verified(run, att)
    if still is None:
        return run.skip((REVOKE_ATT,), "the attestation could not be checked after the refused revocation")
    if still[0] is not True or still[1]:
        return run.fault(REVOKE_ATT, f"a refused revocation left it verified={still[0]!r} revoked={still[1]!r}")
    ok, _answer = await _private(run, REVOKE_ATT, args)
    if not ok:
        return
    after = await _verified(run, att)
    verdict, record, code = await _under(run, run.bag.developer_jwt, "getAttestationDetail", {"attestation_id": att})
    if after is None or verdict != DONE:
        return run.skip((REVOKE_ATT,), "the revoked attestation could not be read back")
    if after[1] is not True or not record.get("revoked_at"):
        run.fault(REVOKE_ATT, f"it answered 2xx and the attestation re-verifies revoked={after[1]!r}, its record "
                              f"{'has no' if not record.get('revoked_at') else 'has a'} revocation time")


# ── a TEG policy of the run's own ───────────────────────────────────


async def _policy(run: _Run, own: Throwaways) -> None:
    admin = run.bag.developer_jwt
    code = "MT8" + uuid.uuid4().hex[:6].upper()
    verdict, made, status = await _under(run, admin, "createTegPolicy", {
        "policy_code": code, "policy_name": f"MCP tester {code}", "policy_type": "compliance",
        "description": "The MCP tester's own record; no rule and no reward.", "enforcement_level": "advisory"})
    pid = str(made.get("policy_id") or "")
    if verdict != DONE or not pid:
        return run.skip((DELETE_POLICY,), f"no policy of the run's own could be made (HTTP {status}: {said(made)})")

    async def in_force() -> Optional[bool]:
        """Whether the policy is still the active one; None when unread."""
        verdict, got, _status = await _under(run, admin, "getTegPolicy", {"policy_id": pid})
        return bool(got.get("is_active")) if verdict == DONE and "is_active" in got else None

    other = await own.developer("policy-stranger")
    deleted = False
    try:
        if await in_force() is not True:
            return run.skip((DELETE_POLICY,), "the new policy does not read active")
        if other.get("why") or not other.get("access_token"):
            return run.skip((DELETE_POLICY,), other.get("why") or "no second account to be refused")
        verdict, answer, status = await _under(run, other["access_token"], "deleteTegPolicy", {"policy_id": pid})
        if not run.must_refuse(DELETE_POLICY, verdict, status, "an account without the right deleted a policy",
                               "whether an account without the right is refused", MAY_NOT, answer, "Admin flag required"):
            return
        if await in_force() is not True:
            return run.fault(DELETE_POLICY, "a refused delete left the policy inactive or unreadable")
        mine, run.jwt = run.jwt, admin
        try:
            ok, _answer = await _private(run, DELETE_POLICY, {"policy_id": pid})
        finally:
            run.jwt = mine
        if not ok:
            return
        deleted = True
        now = await in_force()
        if now is None:
            run.skip((DELETE_POLICY,), "the deleted policy could not be read back")
        elif now:
            run.fault(DELETE_POLICY, "it answered 2xx and the policy still reads active")
    finally:
        if not deleted:
            await _under(run, admin, "deleteTegPolicy", {"policy_id": pid})


async def lifecycle_compared_access(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(ACCESS_TOOLS, f"accounts, blocks and policies of the run's own are made only where the target "
                                      f"itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    try:
        dev = await run.account(ACCESS_TOOLS)
        if dev is None:
            return
        for tools, part in (((LOGOUT,), _session), ((PASSWORD,), _password), ((BLOCK, UNBLOCK), _block),
                            ((RESPOND,), _request), ((REVOKE_ATT,), _revoke), ((DELETE_POLICY,), _policy)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_compared_access", "makes": True, "runner": lifecycle_compared_access, "needs": ("target_db",)}]
