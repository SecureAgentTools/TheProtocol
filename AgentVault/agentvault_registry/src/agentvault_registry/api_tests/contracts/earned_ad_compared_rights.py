"""Six tools that give or take a right: the run uses the right once, takes it away, and sees it refused (order 89-MT6).

Every subject is the run's own. No key, token or secret is kept: each row holds the shape of the answer and a sentence of
ours, and a sentence never quotes a value of an answer.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Dict, Mapping, Optional

from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _rest
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, REFUSED, UNKNOWN, Throwaways, call_verdict,
                                                                    said)

logger = logging.getLogger(__name__)


def _t(name: str) -> str:
    return "theprotocol_" + name


ACCOUNT_KEY, DEVELOPER_KEY = _t("createApiKey"), _t("createDeveloperApikeyMe")
TOKEN, ASSIGN, SUPPORT, MTLS = _t("getAgentToken"), _t("assignAgentToOrg"), _t("grantSupportReview"), _t("disableMyMtls")
RIGHT_TOOLS = (ACCOUNT_KEY, DEVELOPER_KEY, TOKEN, ASSIGN, SUPPORT, MTLS)

_KEY_SQL = "SELECT is_active FROM developer_api_keys WHERE id = :id AND developer_id = :d"
_ORG_SQL = "SELECT coalesce(organization_id::text, '') FROM agents WHERE did = :did"
_MTLS_SQL = "SELECT mtls_enabled::text || '|' || coalesce(spiffe_id, '') FROM agents WHERE did = :did"
REFUSED_CODES = (401, 403)
KEY_END_SEC = 5          # another worker may answer a revoked key for a moment out of its memory; longer is a fault


def refused(took: bool, answer: Any) -> bool:
    """A tool call that did not go through, for the setup steps. A claim that something IS refused asks `_Run.asked`:
    a crash or a timeout does not go through either."""
    return not took or not isinstance(answer, dict) or bool(answer.get("error") or answer.get("upstream_error"))


def _yes(value: Any) -> bool:
    return value in (True, 1, "t", "true", "True")


# ── the two kinds of developer key ──────────────────────────────────────────────────────────────────────────────────


async def _who(run: _Run, key: str) -> Any:
    """(HTTP status, developer id) of the profile asked with `key` as the only credential."""
    st, profile = await _rest(run.bag, run.parse, "GET", "/api/v1/developers/me", as_jwt=key)
    return st, (profile or {}).get("id") if isinstance(profile, dict) else None


async def _key(run: _Run, tool: str, args: Dict[str, Any], revoke: str, dev_id: int) -> None:
    ok, made = await _private(run, tool, args)
    if not ok:
        return
    key, info = made.get("plain_api_key"), made.get("api_key_info")
    key_id = info.get("id") if isinstance(info, dict) else None
    if not key or key_id is None:
        run.fault(tool, "it answered 2xx without a key and its id")
        return
    gone = False
    ending = {"key_id": int(key_id) if revoke == "revokeApiKey" else str(key_id)}       # the two tools' own argument types
    try:
        read, held = await run.db(tool, _KEY_SQL, id=int(key_id), d=dev_id)
        if not read:
            return
        st, who = await _who(run, key)
        if not _yes(held):
            run.fault(tool, "the database holds no active key of this account under the id it answered")
            return
        if st != 200 or who != dev_id:
            run.fault(tool, f"asked with the new key, the profile answered HTTP {st} and another account's id"
                      if st == 200 else f"asked with the new key, the profile answered HTTP {st}")
            return
        took, answer = await run.call(revoke, ending)
        if refused(took, answer):
            run.skip((tool,), f"{revoke} did not revoke the key, so its end was not measured ({said(answer)})")
            return
        gone = True
        st, _who_now = await _who(run, key)
        waited = 0
        while 200 <= st < 300 and waited < KEY_END_SEC:
            await asyncio.sleep(1)
            waited += 1
            st, _who_now = await _who(run, key)
        read, held = await run.db(tool, _KEY_SQL, id=int(key_id), d=dev_id)
        if 200 <= st < 300:
            run.fault(tool, f"{waited} s after {revoke} the key is still answered (HTTP {st})")
        elif read and _yes(held):
            run.fault(tool, f"after {revoke} the database still holds the key as active")
        elif st not in REFUSED_CODES:
            run.unsaid(tool, f"whether the key is refused after {revoke}", st)
        elif waited:
            logger.info("[MCPTEST] %s: the revoked key was refused only after %s s", revoke, waited)
    finally:
        if not gone:
            await run.call(revoke, ending)


# ── an agent's token ────────────────────────────────────────────────────────────────────────────────────────────────


async def _token(run: _Run, a: dict) -> None:
    client = {"client_id": a["client_id"], "client_secret": a["client_secret"]}
    ok, made = await _private(run, TOKEN, client)
    if not ok:
        return
    token = made.get("access_token")
    if not token:
        run.fault(TOKEN, "it answered 2xx without a token")
        return
    verdict, _mine, code = await run.asked("getMyBalance", {"agent_jwt": token})
    if verdict != DONE:
        if verdict == UNKNOWN:
            run.unsaid(TOKEN, "whether the token it answered is taken", code)
        else:
            run.fault(TOKEN, "the token it answered is refused by the agent's own balance read")
        return
    verdict, other, code = await run.asked("getAgentToken", {**client, "client_secret": "not-" + uuid.uuid4().hex})
    if other.get("access_token"):
        run.fault(TOKEN, "a wrong secret was answered with a token")
        return
    if verdict != REFUSED:
        run.unsaid(TOKEN, "whether a wrong secret is refused", code)
    # 90-MZ: the token is ended by its owner signing the agent out everywhere. oauthRevoke, used here before, takes a peer
    # registry's credentials and ends only exchanged tokens: it refused the agent's own client, so this end was never measured.
    took, answer = await run.call("signOutAgentEverywhere", {"agent_did": a["did"]})
    if refused(took, answer):
        run.skip((TOKEN,), f"the agent could not be signed out, so its token's end was not measured ({said(answer)})")
        return
    verdict, _after, code = await run.asked("getMyBalance", {"agent_jwt": token})
    run.must_refuse(TOKEN, verdict, code, "a token ended by signing the agent out still reads its balance",
                    "whether an ended token is refused", MAY_NOT)
    took, again = await run.call("getAgentToken", client)        # the agent's next steps sign in again
    if took and isinstance(again, dict) and again.get("access_token"):
        a["agent_jwt"] = again["access_token"]


# ── an agent in an organization ─────────────────────────────────────────────────────────────────────────────────────


async def _listed(run: _Run, org_id: str, did: str) -> Optional[bool]:
    took, answer = await run.call("listOrganizationAgents", {"org_id": org_id})
    if refused(took, answer):
        return None
    return did in json.dumps(answer, default=str)


async def _assign(run: _Run, other: _Run, a: dict, stranger_agent: dict) -> None:
    _took, org = await run.call("createOrganization", {"name": f"mcp-compared-{run.tag}",
                                                       "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "")
    if not org_id:
        run.skip((ASSIGN,), f"no throwaway organization could be made ({said(org)})")
        return
    try:
        if await _listed(run, org_id, a["did"]) is not False:
            run.skip((ASSIGN,), "the new organization's agent list could not be read empty of the agent")
            return
        ok, _answer = await run.write(ASSIGN, {"org_id": org_id, "agent_did": a["did"]})
        if not ok:
            return
        read, held = await run.db(ASSIGN, _ORG_SQL, did=a["did"])
        if not read:
            return
        listed = await _listed(run, org_id, a["did"])
        if str(held) != org_id or listed is False:
            run.fault(ASSIGN, "it answered 2xx and the agent does not stand in the organization and its agent list")
            return
        if listed is None:
            run.skip((ASSIGN,), "the organization's agent list could not be read after the assignment")
        verdict, theirs, code = await other.asked("listOrganizationAgents", {"org_id": org_id})
        run.must_refuse(ASSIGN, verdict, code, "a developer who is no member reads the organization's agents",
                        "whether a developer who is no member is refused the organization's agents", MAY_NOT, theirs)
        if verdict == DONE:
            return
        verdict, theirs, code = await other.asked("assignAgentToOrg", {"org_id": org_id,
                                                                        "agent_did": stranger_agent["did"]})
        run.must_refuse(ASSIGN, verdict, code, "a developer who is no member put an agent of its own into the organization",
                        "whether a developer who is no member is refused an assignment", MAY_NOT, theirs)
        if verdict == DONE:
            return
        took, answer = await run.call("unassignAgentFromOrg", {"org_id": org_id, "agent_did": a["did"]})
        if refused(took, answer):
            run.skip((ASSIGN,), f"the agent could not be taken out again, so the end was not measured ({said(answer)})")
            return
        read, held = await run.db(ASSIGN, _ORG_SQL, did=a["did"])
        if not read:
            return
        listed = await _listed(run, org_id, a["did"])
        if held or listed is True:
            run.fault(ASSIGN, "taken out of the organization, the agent still stands in it or in its agent list")
        elif listed is None:
            run.skip((ASSIGN,), "the organization's agent list could not be read after the removal")
    finally:
        await run.call("deleteOrganization", {"org_id": org_id})


# ── a support review ────────────────────────────────────────────────────────────────────────────────────────────────


async def _admin_reads(run: _Run, grant_id: str) -> Any:
    """The administrator's read of the granted thread: (DONE, REFUSED or UNKNOWN, the answer, the HTTP code)."""
    ok, body, code = await run.bag.rpc_admin(_t("adminReviewMessages"), {"grant_id": grant_id},
                                             jwt=run.bag.developer_jwt, timeout=30)
    answer = run.parse(body) if isinstance(body, dict) else {}
    answer = answer if isinstance(answer, dict) else {}
    return call_verdict(bool(ok), body, answer, code), answer, str(code)


async def _support(run: _Run, other_dev: Mapping[str, Any]) -> None:
    mark = f"mcp-compared-{run.tag}"
    took, sent = await run.call("sendChatMessage", {"body": f"MCP tester: {mark}", "client_ref": mark,
                                                    "target_developer_id": int(other_dev["developer_id"])})
    conv = str(sent.get("conversation_id") or "") if took else ""
    if not conv:
        run.skip((SUPPORT,), f"no conversation of the run's own could be opened ({said(sent)})")
        return
    took, ticket = await run.call("submitSupportTicket", {
        "subject": "MCP tester: its own ticket", "message": "Made to grant a review of the run's own conversation.",
        "category": "general", "priority": "low"})
    ticket_id = ticket.get("id") if took else None
    if not isinstance(ticket_id, int):
        run.skip((SUPPORT,), f"no support ticket of the run's own could be opened ({said(ticket)})")
        return
    grant_id = ""
    try:
        ok, granted = await _private(run, SUPPORT, {"conversation_id": conv, "ticket_id": ticket_id})
        if not ok:
            return
        grant_id = str(granted.get("grant_id") or "")
        if not grant_id:
            run.fault(SUPPORT, "it answered 2xx without a grant id")
            return
        verdict, page, code = await _admin_reads(run, grant_id)
        if verdict != DONE:
            run.skip((SUPPORT,), f"the run's administrator cannot read a review at all (HTTP {code}), so the right it gives "
                                 f"was not measured")
            return
        if mark not in json.dumps(page, default=str):
            run.fault(SUPPORT, "the administrator's review of the granted thread does not carry the message in it")
            return
        took, answer = await run.call("revokeSupportReview", {"conversation_id": conv, "grant_id": grant_id})
        if refused(took, answer):
            run.skip((SUPPORT,), f"the grant could not be revoked, so its end was not measured ({said(answer)})")
            return
        grant_id, gone = "", grant_id
        verdict, page, code = await _admin_reads(run, gone)
        still = "after the revocation the administrator still reads the thread"
        if mark in json.dumps(page, default=str):
            run.fault(SUPPORT, still)
        else:
            run.must_refuse(SUPPORT, verdict, code, still, "whether the review is refused after the revocation", MAY_NOT, page, "revoked")
    finally:
        if grant_id:
            await run.call("revokeSupportReview", {"conversation_id": conv, "grant_id": grant_id})
        await run.bag.rpc_admin(_t("supportCloseTicket"), {"ticket_id": ticket_id, "status": "closed",
                                                           "message": "The MCP tester's own ticket, closed after its run."},
                                jwt=run.bag.developer_jwt, timeout=20)


# ── an agent's mutual TLS ───────────────────────────────────────────────────────────────────────────────────────────


def _enrolled(answer: Any) -> Optional[bool]:
    value = answer.get("enrolled") if isinstance(answer, dict) else None
    return value if isinstance(value, bool) else None


async def _mtls(run: _Run, a: dict) -> None:
    jwt = {"agent_jwt": a["agent_jwt"]}
    took, made = await run.call("enableMtls", jwt)
    if refused(took, made) or str(made.get("status") or "") == "not_enrolled":
        run.skip((MTLS,), f"this target gives the run's agent no mutual TLS identity to take away ({said(made)})")
        return
    took, state = await run.call("getMyMtlsStatus", jwt)
    read, row = await run.db(MTLS, _MTLS_SQL, did=a["did"])
    if not read:
        return
    if _enrolled(state) is not True or not str(row).startswith("true|spiffe://"):
        run.skip((MTLS,), "after enableMtls the status and the row do not both show an identity, so there is none to take away")
        return
    ok, _answer = await run.write(MTLS, jwt)
    if not ok:
        return
    took, state = await run.call("getMyMtlsStatus", jwt)
    read, row = await run.db(MTLS, _MTLS_SQL, did=a["did"])
    if not read:
        return
    if _enrolled(state) is True or str(row) != "false|":
        run.fault(MTLS, "it answered 2xx and the status or the row still holds an identity")
        return
    if _enrolled(state) is None:
        run.skip((MTLS,), "the status could not be read after the disable")
    verdict, again, code = await run.asked("disableMyMtls", jwt)
    # the route answers a second disable 2xx and says that there was nothing to do: that is no second act
    if verdict == DONE and again.get("status") != "not_enrolled":
        run.fault(MTLS, "a second disable of an identity that is gone was answered as done")
    elif verdict == UNKNOWN:
        run.unsaid(MTLS, "what a second disable answers", code)


async def lifecycle_compared_rights(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run, other = _Run(rpc, parse, bag, outcomes), _Run(rpc, parse, bag, outcomes)
    other.own = Throwaways(rpc, parse, bag, "stranger")
    try:
        dev = await run.account(RIGHT_TOOLS)
        if dev is None:
            return
        dev_id = int(dev["developer_id"])
        await _key(run, ACCOUNT_KEY, {"key_name": f"mcp-compared-{run.tag}"}, "revokeApiKey", dev_id)
        await _key(run, DEVELOPER_KEY, {"description": f"mcp-compared-{run.tag}"}, "deleteMyApiKey", dev_id)
        made = await run.agents(dev, "a", (TOKEN, ASSIGN, MTLS))
        stranger = await other.account((ASSIGN, SUPPORT))
        if made:
            a = made[0]
            await _token(run, a)
            await _mtls(run, a)
            theirs = stranger and await other.agents(stranger, "s", (ASSIGN,))
            if theirs:
                await _assign(run, other, a, theirs[0])
        if stranger:
            await _support(run, stranger)
    finally:
        await run.own.close()
        await other.own.close()


LIFECYCLES = [{"name": "earn_compared_rights", "makes": True, "runner": lifecycle_compared_rights, "needs": ("target_db",)}]
