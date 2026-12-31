"""§MCPTEST30 (V0636): developer tools on objects of the run's own (agentvault2-aa; step 2 of
sessionlogs2026/BACKLOG_2026-10-19_MCP_REFUSAL_ONLY_PASSES.md).

On V0635 each of these passed on one refusal (an id that names nothing, or a body the route refuses). Here:

  CI/CD          a throwaway developer's agent gets two versions and the second made current: deleteVersion removes
                 the first (getMyCicdVersions no longer lists it; deleting the current one is refused 409);
                 triggerDeployment records a manual deployment (no pipeline, so no webhook leaves the frame; the
                 record is born `success`), getDeployment reads it, appendDeploymentLogs and updateDeploymentStatus
                 write it (read back: the log line kept, status cancelled, the error message kept);
                 downloadPipelineTemplate fetches a free template the frame lists, and purchasePipelineTemplate
                 buys a free official one (no author) for the throwaway's agent (V0641, agentvault2-66: price 0, so no
                 TEG call). Each run leaves two things on a persistent frame such as the sandbox: one
                 pipeline_purchases row for its throwaway agent, and +1 on that official template's downloads (no
                 route lowers it); on the nightly pairs and the proofs both go with the teardown
  organizations  an organization of one throwaway developer invites a second one: listOrganizationInvitations
                 lists the invitation, acceptOrgInvitation (the token the invite answers to its inviter) makes a
                 member, removeOrganizationMember removes it (the member list no longer names it); a second
                 invitation is withdrawn (withdrawOrganizationInvitation: status cancelled); the organization is
                 deleted after
  support desk   the first developer's direct message to the second (readThread reads it) and an open ticket of its
                 own: grantSupportReview, getSupportReviewState (the grant live), revokeSupportReview (the grant no
                 longer live); the ticket is closed after through the admin bridge
  agents         resetAgentCredentialsOnboard (a new client id and secret: the old pair refused afterwards, the new
                 one gets a token; a wrong password refused 403), getTegTransactionDetail on a transfer between two
                 agents of the run, recordAchievement (an enabled achievement, no agent named, so nothing is paid;
                 a second record answers already_earned), agentBuilderGenerate (a zip), agentBuilderGenerateTemplate
                 (a template bundle for the first agent, a zip: the route leaves the client secret out of it)

Who may not (90-MZ): a second throwaway developer, no member of the agent's organization, asks deleteVersion,
triggerDeployment, appendDeploymentLogs, updateDeploymentStatus, purchasePipelineTemplate (for the run's agent) and
resetAgentCredentialsOnboard (with its own right password) on the run's agent right before the owner does: each refused
401/403 with the door's words, and the owner's thing read as it was (refusal rows "<tool> on another developer's agent";
tests/test_mcp_cicd_who_90mz.py).

Not here: createTegPolicy and createTegPoliciesBatch (a TEG policy sets rules and rewards on the TEG every agent of the
frame uses, and the tool cannot create one inactive; both since V0641 the setups' own creates), a priced pipeline
template (its price goes to the seller, and nothing brings it back), oauthIntrospect, oauthRevoke and
oauthTokenExchange (the sandbox frames hold no trusted OAuth registry: the routes answer 501), the operator portal
reads (getOperatorMyBundle, getOperatorMyLifecycle, operatorPortalSelfLogs: an approved operator's own account),
relayAction and getRelayStatus (they relay to an agent's own https endpoint, which no agent of the run serves),
downloadBundleViaOnboard (its bundle carries the agent's client secret, and a tool row keeps the first 300 bytes of a
zip answer: the run does not put a credential into a row), getTrustScore (it reads an EigenTrust epoch, which no agent
of the run has yet).
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, MAY_NOT_OR_HIDDEN, NOT_THE_INVITEE
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, by_another, ensure_asked, lc, not_reached, refusal_row, refusal_step, said, step, tool_row, unmeasured,
    zip_answer,
)

CICD = ("theprotocol_deleteVersion", "theprotocol_triggerDeployment", "theprotocol_getDeployment",
        "theprotocol_appendDeploymentLogs", "theprotocol_updateDeploymentStatus", "theprotocol_downloadPipelineTemplate",
        "theprotocol_purchasePipelineTemplate")   # §MCPTEST30 (V0641, agentvault2-66): the free template bought too
ORG = ("theprotocol_listOrganizationInvitations", "theprotocol_acceptOrgInvitation",
       "theprotocol_removeOrganizationMember", "theprotocol_withdrawOrganizationInvitation")
SUPPORT = ("theprotocol_readThread", "theprotocol_grantSupportReview", "theprotocol_getSupportReviewState",
           "theprotocol_revokeSupportReview")
AGENTS = ("theprotocol_resetAgentCredentialsOnboard", "theprotocol_getTegTransactionDetail",
          "theprotocol_recordAchievement", "theprotocol_agentBuilderGenerate", "theprotocol_agentBuilderGenerateTemplate")


def _nm(outcomes: Dict[str, dict], tool: str, why: str) -> None:
    unmeasured(outcomes, tool, "3", why)


def _bug(outcomes: Dict[str, dict], tool: str, why: str) -> None:
    lc()._bugfind(outcomes, tool, "3", f"{tool.replace('theprotocol_', '')}: {why}")


def _rows(v: Any, *keys: str) -> List[Dict[str, Any]]:
    if isinstance(v, list):
        return [r for r in v if isinstance(r, dict)]
    if isinstance(v, dict):
        for k in keys:
            if isinstance(v.get(k), list):
                return [r for r in v[k] if isinstance(r, dict)]
    return []


async def _call(rpc: Any, parse: Any, tool: str, args: Dict[str, Any], jwt: str) -> Tuple[bool, Dict[str, Any], str]:
    """A setup or read-back call, recorded nowhere."""
    ok, body, code = await rpc(tool, args, jwt=jwt, timeout=60)
    inner = parse(body) if isinstance(body, dict) else {}
    return bool(ok), inner if isinstance(inner, dict) else {}, str(code)


def _guarded(tools: Tuple[str, ...]):
    """Runs a part; a raise names every tool of it the part had not recorded yet."""
    def wrap(fn):
        async def run(rpc, parse, bag, outcomes, *a):
            try:
                await fn(rpc, parse, bag, outcomes, *a)
            except Exception as e:                                     # noqa: BLE001
                for tool in tools:
                    if tool not in outcomes:
                        _nm(outcomes, tool, f"the lifecycle raised {type(e).__name__}: {str(e)[:160]} before it "
                                            f"reached this tool")
        return run
    return wrap


# 90-MZ: who may not. Another developer, no member of the agent's organization, asks between the owner's steps.
CICD_DOOR = "require ownership"   # services/agent_cicd_service._get_agent_with_permission: every CI/CD write, 403
NOT_THE_CREATOR = "Only the creator can reset credentials"   # routers/onboarding.reset_agent_credentials, 403
# 90-MZ, the organization's doors (routers/organizations.py; services/org_actor.org_authority)
NOT_ITS_ADMIN = "Insufficient permissions"                     # update, member removal, withdrawal: 403 below the role
ONLY_THE_OWNER_DELETES = "Only the owner can delete the organization"   # delete: 403 for a member who is not the owner
NOT_ITS_ADDRESS = "Invitation is for a different email address"        # accept: 400 (NOT_THE_INVITEE)
BY_A_MEMBER, BY_ANOTHER_PERSON = "by a plain member", "by somebody it was not sent to"
BY_AN_OUTSIDER = "by somebody outside the organization"
BY_AN_ADMIN = "by an administrator, of an agent not theirs"
NOT_ITS_CREATOR = "Only the agent creator can assign agents"          # routers/organizations.assign_agent_to_org, 403
TICKET_NOT_YOURS = "Ticket not found"                                   # routers/support.reply_to_ticket, 404
BY_NOT_THE_REQUESTER = "by somebody who did not open the ticket"
CICD_WHO = ("theprotocol_deleteVersion", "theprotocol_triggerDeployment", "theprotocol_appendDeploymentLogs",
            "theprotocol_updateDeploymentStatus", "theprotocol_purchasePipelineTemplate")
ORG_BY_MEMBER = ("theprotocol_updateOrganization", "theprotocol_deleteOrganization", "theprotocol_removeOrganizationMember",
                 "theprotocol_unassignAgentFromOrg", "theprotocol_removeTeamMember")
# 91-MT: an organization's workflow is made by one of its own agents (services/workflows._may_make_org_workflow, through
# routers/org_commission._door_caller_or_raise, 403). The two switches ahead of it refuse with their own sentences, each naming
# its setting: a row that meets one is NOT MEASURED, never a refusal for who asked.
ORG_WORKFLOW = "theprotocol_createWorkflow"
NOT_ITS_AGENT = "only the organization's own agents commission for it"
ORG_WORKFLOW_SWITCHES = ("ORG_WORKFLOWS_ENABLED", "ORG_AGENT_COMMISSION_ENABLED")
BY_NO_AGENT_OF_IT = "by an agent that is not the organization's"


# ── CI/CD ─────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _achievement(rpc: Any, parse: Any, outcomes: Dict[str, dict], jwt: str) -> None:
    """recordAchievement: the cheapest enabled achievement, no agent named, is awarded and pays nothing; a second record
    answers already_earned; the developer's own list holds it once, unpaid (90-MW)."""
    # an enabled achievement, no agent named: recorded, nothing paid (the cheapest one, a free one where listed)
    tool = "theprotocol_recordAchievement"
    ok, cat, code = await _call(rpc, parse, "theprotocol_getAchievementCatalog", {}, jwt)
    rows = sorted((r for r in _rows(cat, "achievements") if r.get("type")),
                  key=lambda r: float(r.get("payout_avt") or 0))
    if not rows:
        _nm(outcomes, tool, f"the catalog lists no enabled achievement (HTTP {code})")
    else:
        kind = str(rows[0]["type"])
        ok, rec = await step(rpc, parse, tool, "3", {"achievement_type": kind}, jwt, outcomes)
        got = rec.get("achievement") if isinstance(rec.get("achievement"), dict) else {}
        if ok and (rec.get("status") != "awarded" or got.get("type") != kind or float(got.get("payout_avt") or 0)):
            _bug(outcomes, tool, f"the answer reads status={rec.get('status')!r} type={got.get('type')!r} "
                                 f"payout={got.get('payout_avt')!r}, not a fresh award that paid nothing")
        elif ok:
            ok2, again, _c = await _call(rpc, parse, tool, {"achievement_type": kind}, jwt)
            if ok2 and again.get("status") != "already_earned":
                _bug(outcomes, tool, f"a second record answered status={again.get('status')!r}, not already_earned")
            else:                       # 90-MW: the developer's own list holds it once, unpaid
                okm, mine, code_m = await _call(rpc, parse, "theprotocol_getMyAchievements", {}, jwt)
                held = [r for r in _rows(mine, "achievements") if r.get("type") == kind]
                if not okm:
                    _nm(outcomes, tool, f"the developer's achievements could not be read back (HTTP {code_m})")
                elif len(held) != 1 or float(held[0].get("payout_avt") or 0):
                    _bug(outcomes, tool, f"after it was recorded twice the developer's achievements list {kind!r} "
                                         f"{len(held)} time(s), paid {[r.get('payout_avt') for r in held]}")


async def lifecycle_earn_cicd(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    t = Throwaways(rpc, parse, bag, "cicd")
    try:
        dev = await t.developer("cicd")
        ag = await t.agent(dev, "a")
        if ag.get("why"):
            for tool in CICD:
                _nm(outcomes, tool, f"no agent of the run's own: {ag['why']}")
            return
        other = await t.developer("cicd-other", verify=False)   # 90-MZ: no member of the agent's organization
        await _cicd(rpc, parse, bag, outcomes, dev, ag, other)
    finally:
        ensure_asked(outcomes, CICD_WHO)
        await t.close()


@_guarded(CICD)
async def _cicd(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], dev: Dict[str, Any],
                ag: Dict[str, Any], other: Optional[Dict[str, Any]] = None) -> None:
    jwt, did = dev["access_token"], ag["did"]

    async def versions() -> Optional[set]:
        ok, lst, _c = await _call(rpc, parse, "theprotocol_getMyCicdVersions", {"agent_did": did}, jwt)
        return {str(r.get("id")) for r in _rows(lst, "versions")} if ok else None

    async def deployments() -> Optional[List[Dict[str, Any]]]:
        ok, lst, _c = await _call(rpc, parse, "theprotocol_getMyCicdDeployments", {"agent_did": did}, jwt)
        return _rows(lst, "deployments") if ok else None

    async def deployment(dep: str) -> Optional[Dict[str, Any]]:
        ok, got, _c = await _call(rpc, parse, "theprotocol_getDeployment", {"agent_did": did, "deployment_id": dep}, jwt)
        return got if ok else None

    tool = "theprotocol_deleteVersion"
    v_ids: List[str] = []
    ans: Dict[str, Any] = {}
    code = ""
    for v in ("1.0.0", "1.0.1"):
        ok, ans, code = await _call(rpc, parse, "theprotocol_createVersion",
                                    {"agent_did": did, "version": v, "release_notes": "MCP tester: its own version"}, jwt)
        if not (ok and ans.get("version_id")):
            break
        v_ids.append(str(ans["version_id"]))
    if len(v_ids) < 2:
        _nm(outcomes, tool, f"the run's own two versions could not be made (HTTP {code}: {said(ans)})")
    else:
        ok, ans, code = await _call(rpc, parse, "theprotocol_activateVersion",
                                    {"agent_did": did, "version_id": v_ids[1]}, jwt)
        if not ok:
            _nm(outcomes, tool, f"the second version could not be made current (HTTP {code}: {said(ans)})")
        else:
            await refusal_step(rpc, parse, tool, "3", {"agent_did": did, "version_id": v_ids[1]}, jwt, outcomes,
                               "the current version", codes=(409,), text="current version")
            first = {"agent_did": did, "version_id": v_ids[0]}

            async def first_stands() -> Optional[bool]:
                ids = await versions()
                return None if ids is None else v_ids[0] in ids
            if not await by_another(rpc, parse, outcomes, tool, first, other, MAY_NOT, CICD_DOOR, first_stands):
                await _call(rpc, parse, tool, first, jwt)
                not_reached(outcomes, tool)
                ok = False
            else:
                ok, _ = await step(rpc, parse, tool, "3", first, jwt, outcomes)
            if ok:
                ok2, lst, code2 = await _call(rpc, parse, "theprotocol_getMyCicdVersions", {"agent_did": did}, jwt)
                ids = {str(r.get("id")) for r in _rows(lst, "versions")}
                if not ok2:
                    _bug(outcomes, tool, f"getMyCicdVersions could not be read afterwards (HTTP {code2})")
                elif v_ids[0] in ids:
                    _bug(outcomes, tool, "getMyCicdVersions still lists the deleted version")
                elif v_ids[1] not in ids:
                    _bug(outcomes, tool, "getMyCicdVersions no longer lists the current version either")
    # a manual deployment (no pipeline: nothing leaves the frame), born `success`; another developer asks first
    trigger = {"agent_did": did, "environment": "staging"}

    async def none_recorded() -> Optional[bool]:
        rows = await deployments()
        return None if rows is None else rows == []
    if not await by_another(rpc, parse, outcomes, "theprotocol_triggerDeployment", trigger, other, MAY_NOT, CICD_DOOR,
                             none_recorded):
        ok, dep, _c = await _call(rpc, parse, "theprotocol_triggerDeployment", trigger, jwt)
        not_reached(outcomes, "theprotocol_triggerDeployment")
    else:
        ok, dep = await step(rpc, parse, "theprotocol_triggerDeployment", "3", trigger, jwt, outcomes)
    dep_id = str(dep.get("deployment_id")) if ok and dep.get("deployment_id") else None
    if not dep_id:
        for t in CICD[2:5]:
            _nm(outcomes, t, "no deployment of the run's own was recorded")
    else:
        tag = secrets.token_hex(4)
        ok, got = await step(rpc, parse, "theprotocol_getDeployment", "3", {"agent_did": did, "deployment_id": dep_id},
                             jwt, outcomes)
        if ok and (str(got.get("id")) != dep_id or got.get("environment") != "staging"):
            _bug(outcomes, "theprotocol_getDeployment",
                 f"the answer reads id={got.get('id')!r} environment={got.get('environment')!r}, not the run's own")
        line = f"MCP tester log line {tag}"
        theirs = secrets.token_hex(4)                       # 90-MZ: what another developer's refused calls would write

        async def logs_untouched() -> Optional[bool]:
            got_now = await deployment(dep_id)
            return None if got_now is None else theirs not in str(got_now.get("logs") or "")

        async def status_untouched() -> Optional[bool]:
            got_now = await deployment(dep_id)
            return None if got_now is None else (theirs not in str(got_now.get("error_message") or "")
                                                 and str(got_now.get("status") or "").lower() == "success")
        logs = {"agent_did": did, "deployment_id": dep_id, "logs": line}
        if await by_another(rpc, parse, outcomes, "theprotocol_appendDeploymentLogs",
                             {**logs, "logs": f"MCP tester: another developer's line {theirs}"}, other, MAY_NOT, CICD_DOOR,
                             logs_untouched):
            ok_l, _ = await step(rpc, parse, "theprotocol_appendDeploymentLogs", "3", logs, jwt, outcomes)
        else:
            await _call(rpc, parse, "theprotocol_appendDeploymentLogs", logs, jwt)
            ok_l = False
            not_reached(outcomes, "theprotocol_appendDeploymentLogs")
        why = f"MCP tester: its own deployment, cancelled ({tag})"
        status = {"agent_did": did, "deployment_id": dep_id, "status": "cancelled", "error_message": why}
        if await by_another(rpc, parse, outcomes, "theprotocol_updateDeploymentStatus",
                             {**status, "status": "failed", "error_message": f"MCP tester: another developer {theirs}"},
                             other, MAY_NOT, CICD_DOOR, status_untouched):
            ok_s, _ = await step(rpc, parse, "theprotocol_updateDeploymentStatus", "3", status, jwt, outcomes)
        else:
            await _call(rpc, parse, "theprotocol_updateDeploymentStatus", status, jwt)
            ok_s = False
            not_reached(outcomes, "theprotocol_updateDeploymentStatus")
        if ok_l or ok_s:
            ok2, back, code2 = await _call(rpc, parse, "theprotocol_getDeployment",
                                           {"agent_did": did, "deployment_id": dep_id}, jwt)
            if not ok2:
                for t in ("theprotocol_appendDeploymentLogs", "theprotocol_updateDeploymentStatus"):
                    _bug(outcomes, t, f"getDeployment could not be read afterwards (HTTP {code2})")
            else:
                if ok_l and tag not in str(back.get("logs") or ""):
                    _bug(outcomes, "theprotocol_appendDeploymentLogs", "getDeployment does not carry the appended line")
                if ok_s and (str(back.get("status") or "").lower() != "cancelled" or tag not in str(
                        back.get("error_message") or "")):
                    _bug(outcomes, "theprotocol_updateDeploymentStatus",
                         f"getDeployment reads status={back.get('status')!r} and not the error message just written")
    # a free template the frame lists (a priced one answers 402 until bought)
    ok, tpl, code = await _call(rpc, parse, "theprotocol_getPipelineTemplates", {}, jwt)
    free = [r for r in _rows(tpl, "templates") if r.get("id") and not float(r.get("price_teg") or 0)]
    # §MCPTEST30 (V0641, agentvault2-66, with agentvault2-aa's two conditions): a free OFFICIAL template (no author, so no
    # developer's listing statistics move) bought by the run's own agent, which is fresh each run. Price 0, so
    # purchase_template makes no TEG call and emits nothing; it writes a pipeline_purchases row and counts a download on
    # the template, which no route lowers. A priced one is never bought: its price goes to the seller, and nothing
    # brings it back.
    official = [r for r in free if not r.get("author_did")]
    if not official:
        _nm(outcomes, "theprotocol_purchasePipelineTemplate",
            f"this frame lists no free official pipeline template (HTTP {code}, {len(free)} free, none without an "
            "author); a purchase counts a download on its template, so the run buys only an official one")
    else:
        tid, buy = str(official[0]["id"]), {"template_id": str(official[0]["id"]), "buyer_did": did}

        async def downloads_kept() -> Optional[bool]:
            # 90-MZ: a purchase counts a download on its template (services/agent_cicd_service.purchase_template)
            okt, now, _c = await _call(rpc, parse, "theprotocol_getPipelineTemplates", {}, jwt)
            row = next((r for r in _rows(now, "templates") if str(r.get("id")) == tid), None) if okt else None
            if row is None or "downloads" not in row or "downloads" not in official[0]:
                return None
            return row.get("downloads") == official[0].get("downloads")
        if await by_another(rpc, parse, outcomes, "theprotocol_purchasePipelineTemplate", buy, other, MAY_NOT, CICD_DOOR,
                             downloads_kept):
            ok_p, got_p = await step(rpc, parse, "theprotocol_purchasePipelineTemplate", "3", buy, jwt, outcomes)
        else:
            ok_p, got_p = False, {}
            await _call(rpc, parse, "theprotocol_purchasePipelineTemplate", buy, jwt)
            not_reached(outcomes, "theprotocol_purchasePipelineTemplate")
        if ok_p and ("template_config" not in got_p or got_p.get("transaction_id")):
            _bug(outcomes, "theprotocol_purchasePipelineTemplate",
                 f"the free template's purchase answered {sorted(got_p)} with transaction_id "
                 f"{got_p.get('transaction_id')!r}: a free one carries its config and moves nothing")
    if not free:
        _nm(outcomes, "theprotocol_downloadPipelineTemplate",
            f"this frame lists no free pipeline template (HTTP {code}, {len(_rows(tpl, 'templates'))} listed)")
    else:
        ok, got = await step(rpc, parse, "theprotocol_downloadPipelineTemplate", "3", {"template_id": str(free[0]["id"])},
                             jwt, outcomes)
        if ok and got.get("name") != free[0].get("name"):
            _bug(outcomes, "theprotocol_downloadPipelineTemplate",
                 f"the download names {got.get('name')!r}, not the template asked for")


# ── organizations ────────────────────────────────────────────────────────────────────────────────────────────────

async def lifecycle_earn_org(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    t = Throwaways(rpc, parse, bag, "org")
    try:
        owner = await t.developer("org-owner")
        member = await t.developer("org-member")
        why = owner.get("why") or member.get("why")
        if why:
            for tool in ORG:
                _nm(outcomes, tool, f"no two developers of the run's own: {why}")
            return
        mine, theirs = await t.agent(owner, "o"), await t.agent(member, "m")   # 90-MZ: one agent each
        await _org(rpc, parse, bag, outcomes, owner, member, mine, theirs)
    finally:
        ensure_asked(outcomes, ("theprotocol_acceptOrgInvitation",), BY_ANOTHER_PERSON)
        ensure_asked(outcomes, ("theprotocol_assignAgentToOrg",), BY_AN_ADMIN)
        ensure_asked(outcomes, ORG_BY_MEMBER, BY_A_MEMBER)
        ensure_asked(outcomes, ("theprotocol_withdrawOrganizationInvitation",), BY_AN_OUTSIDER)
        ensure_asked(outcomes, (ORG_WORKFLOW,), BY_NO_AGENT_OF_IT)
        await t.close()


async def _org_workflow_by_outsider(rpc: Any, parse: Any, outcomes: Dict[str, dict], oid: str, outsider: Dict[str, Any],
                                    agent: Optional[Dict[str, Any]]) -> None:
    """91-MT: an agent of a developer outside the organization makes a workflow in the organization's name. Refused for who
    asks, and its own list of workflows holds none of that title afterwards (a workflow made is its maker's own)."""
    if not (agent or {}).get("agent_jwt"):
        return ensure_asked(outcomes, (ORG_WORKFLOW,), BY_NO_AGENT_OF_IT,
                            why=f"no agent of the outsider's: {(agent or {}).get('why')}")
    ajwt, title = agent["agent_jwt"], f"MCP tester: not this organization's run {secrets.token_hex(3)}"

    async def none_of_theirs() -> Optional[bool]:
        ok_l, lst, _c = await _call(rpc, parse, "theprotocol_listMyWorkflows", {"agent_jwt": ajwt, "limit": 200},
                                    outsider["access_token"])
        return not any(str(w.get("title")) == title for w in _rows(lst, "workflows")) if ok_l else None
    other = {"access_token": outsider["access_token"], "agent_jwt": ajwt, "did": agent.get("did")}
    await by_another(rpc, parse, outcomes, ORG_WORKFLOW, {
        "agent_jwt": ajwt, "organization_id": oid, "title": title, "total_budget": 0.02,
        "steps": [{"key": "a", "role": "mcp.tester.first", "spec": "MCP tester: never posted", "budget": 0.01}],
    }, other, MAY_NOT, NOT_ITS_AGENT, none_of_theirs, tier="2", what=BY_NO_AGENT_OF_IT)
    name = refusal_row(ORG_WORKFLOW, BY_NO_AGENT_OF_IT)
    excerpt = json.dumps((outcomes.get(name) or {}).get("result_excerpt") or "", default=str)
    off = next((s for s in ORG_WORKFLOW_SWITCHES if f"({s})" in excerpt), None)
    if off and not (outcomes.get(name) or {}).get("healthy"):
        outcomes[name] = lc()._not_measured(name, "2", f"NOT MEASURED: a switch answered first ({off} is off on this "
                                                       "registry), so who asks was not reached")
        outcomes[name]["tool_name"] = name


def _member_ids(lst: Dict[str, Any]) -> set:
    return {str(r.get("developer_id")) for r in _rows(lst, "members")}


@_guarded(ORG)
async def _org_agents_and_team(rpc: Any, parse: Any, outcomes: Dict[str, dict], oid: str, owner: Dict[str, Any],
                               member: Dict[str, Any], mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]]) -> None:
    """90-MZ: the organization's agents and teams. The owner, an administrator, assigns the member's agent: only its
    creator may (routers/organizations.assign_agent_to_org). The plain member takes the owner's agent out of the
    organization and the owner out of a team: an administrator's acts. Each thing is read right after by the owner."""
    jwt = owner["access_token"]

    async def org_agents() -> Optional[set]:
        ok_a, lst, _c = await _call(rpc, parse, "theprotocol_listOrganizationAgents", {"org_id": oid}, jwt)
        return {str(r.get("did") or r.get("agent_did")) for r in _rows(lst, "agents")} if ok_a else None
    if not (theirs or {}).get("did"):
        ensure_asked(outcomes, ("theprotocol_assignAgentToOrg",), BY_AN_ADMIN,
                     why=f"no agent of the member's: {(theirs or {}).get('why')}")
    else:
        tdid = str(theirs["did"])

        async def theirs_outside() -> Optional[bool]:
            got = await org_agents()
            return None if got is None else tdid not in got
        await by_another(rpc, parse, outcomes, "theprotocol_assignAgentToOrg", {"org_id": oid, "agent_did": tdid}, owner,
                         MAY_NOT, NOT_ITS_CREATOR, theirs_outside, what=BY_AN_ADMIN)
        if await theirs_outside() is False:                     # let through: the member's agent is taken out again
            await _call(rpc, parse, "theprotocol_unassignAgentFromOrg", {"org_id": oid, "agent_did": tdid}, jwt)
    if not (mine or {}).get("did"):
        ensure_asked(outcomes, ("theprotocol_unassignAgentFromOrg",), BY_A_MEMBER,
                     why=f"no agent of the owner's: {(mine or {}).get('why')}")
    else:
        mdid = str(mine["did"])
        ok_s, ans, code_s = await _call(rpc, parse, "theprotocol_assignAgentToOrg", {"org_id": oid, "agent_did": mdid}, jwt)
        if not ok_s:
            ensure_asked(outcomes, ("theprotocol_unassignAgentFromOrg",), BY_A_MEMBER,
                         why=f"the owner could not assign its own agent (HTTP {code_s}: {said(ans)})")
        else:
            async def mine_inside() -> Optional[bool]:
                got = await org_agents()
                return None if got is None else mdid in got
            try:
                await by_another(rpc, parse, outcomes, "theprotocol_unassignAgentFromOrg",
                                 {"org_id": oid, "agent_did": mdid}, member, MAY_NOT, NOT_ITS_ADMIN, mine_inside,
                                 what=BY_A_MEMBER)
            finally:
                await _call(rpc, parse, "theprotocol_unassignAgentFromOrg", {"org_id": oid, "agent_did": mdid}, jwt)
    ok_t, team, code_t = await _call(rpc, parse, "theprotocol_createOrganizationTeam",
                                     {"org_id": oid, "name": f"mcp-fixture-team-{secrets.token_hex(2)}",
                                      "description": "The MCP tester's team: deleted with its organization."}, jwt)
    tid = str(team.get("id")) if ok_t and team.get("id") else None
    ok_m = False
    if tid:
        ok_m, ans, code_t = await _call(rpc, parse, "theprotocol_addTeamMember",
                                        {"org_id": oid, "team_id": tid, "developer_id": int(owner["developer_id"]),
                                         "role": "member"}, jwt)
        team = ans

    async def in_team() -> Optional[int]:
        ok_g, got, _c = await _call(rpc, parse, "theprotocol_getOrganizationTeam", {"org_id": oid, "team_id": tid}, jwt)
        n = got.get("member_count") if ok_g else None
        return n if isinstance(n, int) else None
    n0 = await in_team() if ok_m else None
    if not n0:
        ensure_asked(outcomes, ("theprotocol_removeTeamMember",), BY_A_MEMBER,
                     why=f"no team of the run's own with the owner in it (HTTP {code_t}: {said(team)})")
        return

    async def team_stands() -> Optional[bool]:
        n = await in_team()
        return None if n is None else n == n0
    await by_another(rpc, parse, outcomes, "theprotocol_removeTeamMember",
                     {"org_id": oid, "team_id": tid, "developer_id": int(owner["developer_id"])}, member, MAY_NOT,
                     NOT_ITS_ADMIN, team_stands, what=BY_A_MEMBER)


async def _org(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], owner: Dict[str, Any],
               member: Dict[str, Any], mine: Optional[Dict[str, Any]] = None,
               theirs: Optional[Dict[str, Any]] = None) -> None:
    jwt = owner["access_token"]
    ok, org, code = await _call(rpc, parse, "theprotocol_createOrganization",
                                {"name": f"mcp-fixture-org-{int(time.time())}-{secrets.token_hex(2)}",
                                 "description": "The MCP tester's organization: deleted after its run."}, jwt)
    oid = str(org.get("id")) if ok and org.get("id") else None
    if not oid:
        for tool in ORG:
            _nm(outcomes, tool, f"no organization of the run's own could be made (HTTP {code}: {said(org)})")
        return
    async def org_reads() -> Optional[Dict[str, Any]]:
        ok_o, got, _c = await _call(rpc, parse, "theprotocol_getOrganization", {"org_id": oid}, jwt)
        return got if ok_o else None

    async def invitation_pending(email: str = "", iid: str = "") -> Optional[bool]:
        ok_l, lst, _c = await _call(rpc, parse, "theprotocol_listOrganizationInvitations", {"org_id": oid}, jwt)
        row = next((r for r in _rows(lst, "invitations") if (iid and str(r.get("id")) == iid) or
                    (email and str(r.get("email") or "").lower() == email.lower())), None) if ok_l else None
        return None if row is None else str(row.get("status") or "").lower() == "pending"

    async def owner_listed() -> Optional[bool]:
        ok_m, mem, _c = await _call(rpc, parse, "theprotocol_listOrganizationMembers", {"org_id": oid}, jwt)
        return str(owner["developer_id"]) in _member_ids(mem) if ok_m else None
    try:
        # 91-MT: before the invitation, the member's developer is outside the organization and its agent none of the organization's
        await _org_workflow_by_outsider(rpc, parse, outcomes, oid, member, theirs)
        ok, inv, code = await _call(rpc, parse, "theprotocol_inviteOrganizationMember",
                                    {"org_id": oid, "email": member["email"], "role": "member"}, jwt)
        token = inv.get("token") if ok else None
        ok, lst = await step(rpc, parse, "theprotocol_listOrganizationInvitations", "3", {"org_id": oid}, jwt, outcomes)
        if ok and not any(str(r.get("email") or "").lower() == member["email"].lower()
                          for r in _rows(lst, "invitations")):
            _bug(outcomes, "theprotocol_listOrganizationInvitations", "the invitation just sent is not listed")
        if not token:
            _nm(outcomes, "theprotocol_acceptOrgInvitation", f"the invite answered no token (HTTP {code}: {said(inv)})")
            _nm(outcomes, "theprotocol_removeOrganizationMember", "no member of the run's own joined")
        else:
            # 90-MZ: the owner, to whom it was not sent, accepts the member's invitation first: refused 400 for the address
            await by_another(rpc, parse, outcomes, "theprotocol_acceptOrgInvitation", {"token": token}, owner,
                             NOT_THE_INVITEE, NOT_ITS_ADDRESS, lambda: invitation_pending(email=member["email"]),
                             what=BY_ANOTHER_PERSON)
            ok, _ = await step(rpc, parse, "theprotocol_acceptOrgInvitation", "3", {"token": token},
                               member["access_token"], outcomes)
            if not ok:
                _nm(outcomes, "theprotocol_removeOrganizationMember", "no member of the run's own joined")
            else:
                ok_m, mem, _c = await _call(rpc, parse, "theprotocol_listOrganizationMembers", {"org_id": oid}, jwt)
                if ok_m and str(member["developer_id"]) not in _member_ids(mem):
                    _bug(outcomes, "theprotocol_acceptOrgInvitation", "the member list does not name the new member")
                # 90-MZ: the plain member renames the organization, deletes it, removes its owner: each refused
                was = await org_reads() or {}

                async def org_unchanged() -> Optional[bool]:
                    now = await org_reads()
                    return None if now is None or not was else (now.get("name"), now.get("description")) == (
                        was.get("name"), was.get("description"))
                await by_another(rpc, parse, outcomes, "theprotocol_updateOrganization",
                                 {"org_id": oid, "description": f"MCP tester: a plain member's words {secrets.token_hex(3)}"},
                                 member, MAY_NOT, NOT_ITS_ADMIN, org_unchanged, what=BY_A_MEMBER)

                async def org_stands() -> Optional[bool]:
                    ok_o, got, code_o = await _call(rpc, parse, "theprotocol_getOrganization", {"org_id": oid}, jwt)
                    return True if ok_o and str(got.get("id")) == oid else (False if str(code_o) == "404" else None)
                await by_another(rpc, parse, outcomes, "theprotocol_deleteOrganization", {"org_id": oid}, member,
                                 MAY_NOT, ONLY_THE_OWNER_DELETES, org_stands, what=BY_A_MEMBER)
                await by_another(rpc, parse, outcomes, "theprotocol_removeOrganizationMember",
                                 {"org_id": oid, "developer_id": int(owner["developer_id"])}, member, MAY_NOT,
                                 NOT_ITS_ADMIN, owner_listed, what=BY_A_MEMBER)
                await _org_agents_and_team(rpc, parse, outcomes, oid, owner, member, mine, theirs)
                ok, _ = await step(rpc, parse, "theprotocol_removeOrganizationMember", "3",
                                   {"org_id": oid, "developer_id": int(member["developer_id"])}, jwt, outcomes)
                if ok:
                    ok_m, mem, code_m = await _call(rpc, parse, "theprotocol_listOrganizationMembers", {"org_id": oid},
                                                    jwt)
                    if not ok_m:
                        _bug(outcomes, "theprotocol_removeOrganizationMember",
                             f"the member list could not be read afterwards (HTTP {code_m})")
                    elif str(member["developer_id"]) in _member_ids(mem):
                        _bug(outcomes, "theprotocol_removeOrganizationMember", "the removed member is still listed")
        other = f"mcp-fixture-invitee-{secrets.token_hex(3)}@throwaway-pl.example.com"
        ok, inv2, code = await _call(rpc, parse, "theprotocol_inviteOrganizationMember",
                                     {"org_id": oid, "email": other, "role": "member"}, jwt)
        iid = (inv2.get("invitation_id") or inv2.get("id")) if ok else None
        if not iid:
            _nm(outcomes, "theprotocol_withdrawOrganizationInvitation",
                f"no second invitation could be sent (HTTP {code}: {said(inv2)})")
        else:
            # 90-MZ: the member just removed, now outside the organization, withdraws it first
            await by_another(rpc, parse, outcomes, "theprotocol_withdrawOrganizationInvitation",
                             {"org_id": oid, "invitation_id": str(iid)}, member, MAY_NOT, NOT_ITS_ADMIN,
                             lambda: invitation_pending(iid=str(iid)), what=BY_AN_OUTSIDER)
            ok, ans = await step(rpc, parse, "theprotocol_withdrawOrganizationInvitation", "3",
                                 {"org_id": oid, "invitation_id": str(iid)}, jwt, outcomes)
            if ok and str(ans.get("status") or "").lower() != "cancelled":
                _bug(outcomes, "theprotocol_withdrawOrganizationInvitation",
                     f"the withdrawal answered status={ans.get('status')!r}")
            elif ok:
                ok_l, lst, _c = await _call(rpc, parse, "theprotocol_listOrganizationInvitations", {"org_id": oid}, jwt)
                row = next((r for r in _rows(lst, "invitations") if str(r.get("id")) == str(iid)), None)
                if ok_l and row is not None and str(row.get("status") or "").lower() == "pending":
                    _bug(outcomes, "theprotocol_withdrawOrganizationInvitation", "the list still reads it pending")
    finally:
        await _call(rpc, parse, "theprotocol_deleteOrganization", {"org_id": oid}, jwt)


# ── the support desk ─────────────────────────────────────────────────────────────────────────────────────────────

async def lifecycle_earn_support_review(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    t = Throwaways(rpc, parse, bag, "support")
    try:
        owner = await t.developer("support-owner")
        other = await t.developer("support-other")
        why = owner.get("why") or other.get("why")
        if why:
            for tool in SUPPORT:
                _nm(outcomes, tool, f"no two developers of the run's own: {why}")
            return
        await _support(rpc, parse, bag, outcomes, owner, other)
    finally:
        ensure_asked(outcomes, ("theprotocol_replySupportTicket",), BY_NOT_THE_REQUESTER)
        await t.close()


def _grant(st: Dict[str, Any], gid: str) -> Dict[str, Any]:
    return next((g for g in _rows(st, "grants") if str(g.get("grant_id")) == gid), {})


@_guarded(SUPPORT)
async def _support(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], owner: Dict[str, Any],
                   other: Dict[str, Any]) -> None:
    jwt, tag = owner["access_token"], secrets.token_hex(4)
    ok, msg, code = await _call(rpc, parse, "theprotocol_sendChatMessage",
                                {"body": f"MCP tester: a message of its own ({tag})",
                                 "target_developer_id": int(other["developer_id"]),
                                 "client_ref": f"mcp-fixture-{secrets.token_hex(6)}"}, jwt)
    conv = str(msg.get("conversation_id")) if ok and msg.get("conversation_id") else None
    if not conv:
        for tool in SUPPORT:
            _nm(outcomes, tool, f"no conversation of the run's own could be opened (HTTP {code}: {said(msg)})")
        return
    ok, page = await step(rpc, parse, "theprotocol_readThread", "3", {"conversation_id": conv}, jwt, outcomes)
    if ok and tag not in json.dumps(_rows(page, "messages"), default=str):
        _bug(outcomes, "theprotocol_readThread", "the thread does not carry the message just sent")
    ok, tk, code = await _call(rpc, parse, "theprotocol_submitSupportTicket",
                               {"subject": "MCP tester: its own ticket",
                                "message": "Made to grant a review of the run's own conversation, then closed.",
                                "category": "general", "priority": "low"}, jwt)
    ticket = tk.get("id") if ok else None
    if not isinstance(ticket, int):
        for tool in SUPPORT[1:]:
            _nm(outcomes, tool, f"no support ticket of the run's own could be opened (HTTP {code}: {said(tk)})")
        return
    try:
        # 90-MZ: the other developer replies to the owner's ticket first: 404, and the ticket holds what it held
        async def messages() -> Optional[int]:
            okd, got, _c = await _call(rpc, parse, "theprotocol_getSupportTicketDetail", {"ticket_id": str(ticket)}, jwt)
            return len(got["messages"]) if okd and isinstance(got.get("messages"), list) else None
        n0 = await messages()
        if n0 is None:
            ensure_asked(outcomes, ("theprotocol_replySupportTicket",), BY_NOT_THE_REQUESTER,
                         why="the run's own ticket could not be read")
        else:
            async def ticket_stands() -> Optional[bool]:
                n = await messages()
                return None if n is None else n == n0
            await by_another(rpc, parse, outcomes, "theprotocol_replySupportTicket",
                             {"ticket_id": str(ticket), "message": f"MCP tester: another developer's words ({tag})"}, other,
                             MAY_NOT_OR_HIDDEN, TICKET_NOT_YOURS, ticket_stands, what=BY_NOT_THE_REQUESTER)
        ok, gr = await step(rpc, parse, "theprotocol_grantSupportReview", "3",
                            {"conversation_id": conv, "ticket_id": ticket}, jwt, outcomes)
        gid = str(gr.get("grant_id")) if ok and gr.get("grant_id") else None
        if ok and not gid:
            _bug(outcomes, "theprotocol_grantSupportReview", "answered 2xx without a grant id")
        ok, st = await step(rpc, parse, "theprotocol_getSupportReviewState", "3", {"conversation_id": conv}, jwt,
                            outcomes)
        if ok and gid and _grant(st, gid).get("live") is not True:
            _bug(outcomes, "theprotocol_getSupportReviewState", "the state does not read the grant just issued as live")
        if not gid:
            _nm(outcomes, "theprotocol_revokeSupportReview", "no grant of the run's own was issued")
        else:
            ok, ans = await step(rpc, parse, "theprotocol_revokeSupportReview", "3",
                                 {"conversation_id": conv, "grant_id": gid}, jwt, outcomes)
            if ok:
                ok2, st2, code2 = await _call(rpc, parse, "theprotocol_getSupportReviewState",
                                              {"conversation_id": conv}, jwt)
                g = _grant(st2, gid) if ok2 else {}
                if not ok2:
                    _bug(outcomes, "theprotocol_revokeSupportReview",
                         f"the review state could not be read afterwards (HTTP {code2})")
                elif g.get("live") is not False or not g.get("revoked_at"):
                    _bug(outcomes, "theprotocol_revokeSupportReview",
                         f"the state reads live={g.get('live')!r} revoked_at={g.get('revoked_at')!r} afterwards")
    finally:
        rpc_admin = getattr(bag, "rpc_admin", None)
        if rpc_admin is not None:
            await rpc_admin("theprotocol_supportCloseTicket",
                            {"ticket_id": ticket, "status": "closed",
                             "message": "The MCP tester's own ticket, closed after its run."},
                            jwt=bag.developer_jwt, timeout=20)


# ── agents ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def lifecycle_earn_dev_agents(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    t = Throwaways(rpc, parse, bag, "dev-agents")
    try:
        dev = await t.developer("dev-agents")
        a1 = await t.agent(dev, "a")
        a2 = await t.agent(dev, "b")
        why = a1.get("why") or a2.get("why")
        if why:
            for tool in AGENTS:
                _nm(outcomes, tool, f"no two agents of the run's own: {why}")
            return
        other = await t.developer("dev-agents-other", verify=False)   # 90-MZ: a second developer, its own password
        await _dev_agents(rpc, parse, bag, outcomes, dev, a1, a2, other)
    finally:
        ensure_asked(outcomes, ("theprotocol_resetAgentCredentialsOnboard",))
        await t.close()


async def _token_for(rpc: Any, parse: Any, cid: str, secret: str, jwt: str) -> Tuple[bool, str]:
    ok, body, code = await rpc("theprotocol_getAgentToken", {"client_id": cid, "client_secret": secret}, jwt=jwt,
                               timeout=20)
    tok = parse(body) if isinstance(body, dict) else {}
    return bool(ok and isinstance(tok, dict) and tok.get("access_token")), str(code)


@_guarded(AGENTS)
async def _dev_agents(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict], dev: Dict[str, Any],
                      a1: Dict[str, Any], a2: Dict[str, Any], other: Optional[Dict[str, Any]] = None) -> None:
    jwt = dev["access_token"]
    # a transfer between the run's two agents (the first holds the frame's grant), then its ledger record
    tool = "theprotocol_getTegTransactionDetail"
    ok, tx, code = await _call(rpc, parse, "theprotocol_transferUnits",
                               {"recipient_did": a2["did"], "amount": "0.5",
                                "message": "MCP tester: between two agents of its own"}, a1["agent_jwt"])
    txid = str(tx.get("transaction_id")) if ok and tx.get("transaction_id") else None
    if not txid:
        _nm(outcomes, tool, f"no transfer of the run's own could be made (HTTP {code}: {said(tx)})")
    else:
        for _ in range(8):                                     # the ledger records the transfer a moment later
            seen, _ans, _c = await _call(rpc, parse, tool, {"transaction_id": txid}, jwt)
            if seen:
                break
            await asyncio.sleep(2)
        ok, got = await step(rpc, parse, tool, "3", {"transaction_id": txid}, jwt, outcomes)
        if ok and (str(got.get("transaction_id")) != txid or str(got.get("to")) != a2["did"]):
            _bug(outcomes, tool, f"the record reads transaction_id={got.get('transaction_id')!r} to={got.get('to')!r}, "
                                 f"not the run's own transfer")
    # the second agent's credentials reset with the owner's password: a new client id and secret
    tool = "theprotocol_resetAgentCredentialsOnboard"
    await refusal_step(rpc, parse, tool, "3", {"agent_did": a2["did"], "password": dev["password"] + "-not-it"}, jwt,
                       outcomes, "with a wrong password", codes=(403,), text="invalid password")

    async def old_pair_works() -> Optional[bool]:
        return (await _token_for(rpc, parse, a2["client_id"], a2["client_secret"], jwt))[0]
    mine = {"agent_did": a2["did"], "password": dev["password"]}
    # 90-MZ: another developer, with its own right password, resets the run's agent: the same 403 as a wrong password, so
    # only the door's words say who (routers/onboarding.reset_agent_credentials)
    if await by_another(rpc, parse, outcomes, tool, {"agent_did": a2["did"], "password": (other or {}).get("password")},
                         other, MAY_NOT, NOT_THE_CREATOR, old_pair_works):
        ok, ans = await step(rpc, parse, tool, "3", mine, jwt, outcomes)
    else:
        ok, ans = False, {}
        await _call(rpc, parse, tool, mine, jwt)
        not_reached(outcomes, tool)
    if ok:
        cid, secret = ans.get("client_id"), ans.get("client_secret")
        if not (cid and secret) or cid == a2["client_id"]:
            _bug(outcomes, tool, "answered 2xx without a new client id and secret")
        else:
            old_ok, _c = await _token_for(rpc, parse, a2["client_id"], a2["client_secret"], jwt)
            new_ok, code_n = await _token_for(rpc, parse, cid, secret, jwt)
            if old_ok:
                _bug(outcomes, tool, "the OLD credentials still get an agent token after the reset")
            elif not new_ok:
                _bug(outcomes, tool, f"the NEW credentials get no agent token (HTTP {code_n})")
    await _achievement(rpc, parse, outcomes, jwt)
    # the agent builder: a package for a simple wrapper, a zip
    tool = "theprotocol_agentBuilderGenerate"
    ok, pkg = await step(rpc, parse, tool, "3", {"spec": {
        "agent_name": "MCP fixture builder", "agent_description": "The MCP tester's generated package, discarded.",
        "agent_builder_type": "simple_wrapper", "wrapper_llm_backend_type": "local_openai_compatible",
        "wrapper_model_name": "mcp-fixture-model", "wrapper_system_prompt": "Answer briefly."}}, jwt, outcomes)
    if ok and not zip_answer(pkg)[0]:          # V0640: the PK signature in raw, or the manifest's files
        _bug(outcomes, tool, "answered 2xx without a zip archive")
    # the template bundle for the first agent (its DID and client id; the route leaves the secret out), a zip
    tool = "theprotocol_agentBuilderGenerateTemplate"
    ok, lst, code = await _call(rpc, parse, "theprotocol_listAgentBuilderTemplates", {}, jwt)
    avail = [r for r in _rows(lst, "templates") if r.get("available") and r.get("template_id")]
    if not avail:
        _nm(outcomes, tool, f"this frame lists no available agent template (HTTP {code})")
    else:
        ok, pkg = await step(rpc, parse, tool, "3", {"template_spec": {
            "template_id": str(avail[0]["template_id"]), "agent_name": "MCP fixture template",
            "human_readable_id": "mcp-fixture-template", "agent_did": a1["did"], "client_id": a1["client_id"]}},
            jwt, outcomes)
        if ok and not zip_answer(pkg)[0]:
            _bug(outcomes, tool, "answered 2xx without a zip archive")


# ── what the outside view found (V0650, tester batch 1 item 3, Guild order gwo_2015b757c94ce69138500df6) ─────────────

ONBOARD_NAMED = "onboarding: create_agent names its placeholder card after agent_name"
# §MCPTEST30 (V0650, tester batch 2 item 5, Guild order gwo_e3bad842b1a5943022b01d40): the outside view's V0649 re-check
# (the dev machine, 2026-10-31; order (n), session-release's 19a504ab8) found the credential and the manual naming two
# addresses for one registry (on EU: https://theprotocol.cloud and https://eu.theprotocol.cloud)
ONBOARD_MANUAL = "onboarding: the operator manual names the registry address its credentials name"
_MANUAL_URL = re.compile(r"`REGISTRY_URL`\s*(?:\|\s*|=\s*)`([^`\s]+)`")


def manual_registry_url(text: str) -> Optional[str]:
    """The registry URL the served operator manual was filled in with: its live-facts line (`REGISTRY_URL` | `<url>`,
    or the degraded `REGISTRY_URL` = `<url>`); None when it carries neither."""
    m = _MANUAL_URL.search(text or "")
    return m.group(1).rstrip("/") if m else None


async def _manual_names_the_credential_home(http: Any, outcomes: Dict[str, dict], home: Any, t0: float) -> None:
    """The manual a client downloads names the address the credential create_agent just issued names: the console decides
    "this registry or another" by a credential's origin, so two addresses for one registry split one client in two
    (routers/downloads._manual_base_url, V0650). Public reads only; the row keeps the two addresses, which are public."""
    if not home:
        return _nm(outcomes, ONBOARD_MANUAL, "create_agent's answer names no registry_url, so no credential named a "
                                             "home to compare the manual with")
    code, text = await http("GET", "/api/v1/downloads/CLAUDE.md")
    ms = int((time.time() - t0) * 1000)
    if not str(code).startswith("2"):
        return tool_row(ONBOARD_MANUAL, outcomes, "3", False, code, ms,
                        f"the operator manual (/api/v1/downloads/CLAUDE.md) answered HTTP {code or '?'}", {})
    named = manual_registry_url(text)
    if named is None:
        return _nm(outcomes, ONBOARD_MANUAL, "the operator manual carries no REGISTRY_URL line (its live-facts block is "
                                             "gone), so the address it was filled in with cannot be read")
    want = str(home).rstrip("/")
    fail = None if named == want else (
        f"the operator manual names {named!r} as REGISTRY_URL while the credential create_agent issued names {want!r}: "
        f"a client that reads both meets two addresses for one registry (the outside view's V0649 re-check)")
    tool_row(ONBOARD_MANUAL, outcomes, "3", fail is None, code, ms, fail,
             {"manual_registry_url": named, "credential_registry_url": want})


async def lifecycle_earn_onboard_agent_name(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The external test's run 1 (a newcomer from outside, 2026-10-30) created its agents the manuals' way, POST
    /api/v1/onboard/create_agent with agent_host and agent_name, and the placeholder card came out named after the host:
    the schema dropped agent_name silently (fixed in V0649). A developer of the run's own asks for a bootstrap token
    and creates an agent that way; the card the registry built (getAgentCardById) must carry the agent_name sent. Its
    host is a name under theprotocol.cloud that no DNS record answers (NXDOMAIN, and no one else can make it answer):
    from V0650 this rail refuses a special-use name such as .invalid (session-release's order (e), 4aba8d0e3), and a
    domain someone else owns could one day serve a card the pull-sync would read. The agent's balance goes back to the treasury and
    it is deleted with its developer (Throwaways.adopt, close). The row keeps the two names and the card id, never the
    credentials the creation answers."""
    http = getattr(bag, "http_in_target", None)
    if http is None:
        return _nm(outcomes, ONBOARD_NAMED, "this flow has no in-target transport (bag.http_in_target): the onboarding "
                                            "route takes a Bootstrap-Token header, which the MCP bridges cannot send")
    tag = secrets.token_hex(3)
    t0 = time.time()
    t = Throwaways(rpc, parse, bag, "onboard-agent-name")
    try:
        dev = await t.developer("onboard-agent-name")
        if dev.get("why"):
            return _nm(outcomes, ONBOARD_NAMED, f"no developer of the run's own: {dev['why']}")
        jwt = dev["access_token"]
        code, text = await http("POST", "/api/v1/onboard/bootstrap/request-token", bearer=jwt, body=json.dumps(
            {"agent_type_hint": "mcp_tester", "requested_by": "mcp_tester_onboard_agent_name"}).encode())
        try:
            token = (json.loads(text) or {}).get("bootstrap_token") if str(code).startswith("2") else None
        except ValueError:
            token = None
        if not token:
            return _nm(outcomes, ONBOARD_NAMED, f"the run's developer got no bootstrap token (HTTP {code or '?'})")
        name = f"MCP tester named card {tag}"
        code, text = await http("POST", "/api/v1/onboard/create_agent", headers={"Bootstrap-Token": token},
                                body=json.dumps({"agent_did_method": "theprotocol", "agent_name": name,
                                                 "agent_host": f"https://mcp-fixture-{tag}.tester.theprotocol.cloud"}).encode())
        try:
            made = json.loads(text) if str(code).startswith("2") else {}
        except ValueError:
            made = {}
        made = made if isinstance(made, dict) else {}
        did, card_id = made.get("agent_did"), made.get("agent_card_id")
        if did:
            t.adopt(did, jwt)
        await _manual_names_the_credential_home(http, outcomes, made.get("registry_url"), t0)
        if not (did and card_id):
            return tool_row(ONBOARD_NAMED, outcomes, "3", False, code, int((time.time() - t0) * 1000),
                            f"create_agent with agent_host and agent_name answered HTTP {code or '?'} without an "
                            f"agent_did and an agent_card_id", {"agent_name": name})
        ok, body, c2 = await rpc("theprotocol_getAgentCardById", {"card_id": str(card_id)}, jwt=jwt, timeout=20)
        card = parse(body) if isinstance(body, dict) else {}
        got = (card.get("card_data") or {}).get("name") if ok and isinstance(card, dict) else None
        fail = None if got == name else (
            f"the placeholder card is named {got!r}, not the agent_name sent ({name!r}): the outside view's run 1 "
            f"found it named after the host" if ok else f"getAgentCardById answered HTTP {c2} for the new card")
        tool_row(ONBOARD_NAMED, outcomes, "3", fail is None, code, int((time.time() - t0) * 1000), fail,
                 {"agent_name": name, "card_name": got, "agent_card_id": str(card_id)})
    finally:
        await t.close()
        if ONBOARD_MANUAL not in outcomes:
            _nm(outcomes, ONBOARD_MANUAL, "the onboarding lifecycle created no agent, so no credential named a home")


MANIFEST = "theprotocol_getDownloadsManifest"
_HEX64 = re.compile(r"[0-9a-f]{64}")


def manifest_findings(files: List[Dict[str, Any]], served: Dict[str, Optional[bytes]]
                      ) -> Tuple[List[str], List[str], int]:
    """(findings, unread, checked): each listed file held to its download (`served`: url -> the bytes, None when they
    could not be read). A file served as stored matches the size and sha256 the manifest gives; a file rendered per
    request gives neither (no download of it equals the stored file) and keeps its template's under keys of its own
    (routers/downloads.downloads_manifest, V0650)."""
    findings: List[str] = []
    unread: List[str] = []
    checked = 0
    for e in files:
        name, url = str(e.get("filename") or "?"), str(e.get("url") or "")
        if e.get("available") is False:
            continue
        raw = served.get(url)
        if raw is None:
            unread.append(name)
            continue
        checked += 1
        if e.get("rendered_per_request") is True:
            if e.get("size_bytes") is not None or e.get("sha256") is not None:
                findings.append(f"{name} is rendered per request, yet the manifest gives it a size or a sha256 "
                                f"(size_bytes={e.get('size_bytes')!r}) that no download of it matches")
            if not (isinstance(e.get("template_size_bytes"), int)
                    and _HEX64.fullmatch(str(e.get("template_sha256") or ""))):
                findings.append(f"{name} is rendered per request and the manifest names no template_size_bytes and "
                                f"template_sha256")
            continue
        size, digest = e.get("size_bytes"), str(e.get("sha256") or "")
        if size != len(raw):
            findings.append(f"the manifest says {name} has {size!r} bytes, its download has {len(raw)}")
        if digest != hashlib.sha256(raw).hexdigest():
            findings.append(f"the manifest's sha256 for {name} ({digest[:12] or 'none'}) is not its download's")
    return findings, unread, checked


async def lifecycle_earn_downloads_as_served(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """§MCPTEST30 (V0650, tester batch 2 item 5, Guild order gwo_e3bad842b1a5943022b01d40): the outside view's V0649
    re-check (the dev machine, 2026-10-31; order (n), session-release's 19a504ab8) checked each download against the
    manifest and refused an honest CLAUDE.md: the manifest named 35621 bytes and the download had 36733, since the
    manual is rendered per request. getDownloadsManifest is read and every file it lists downloaded inside the target:
    a file served as stored must match its size and sha256, a file rendered per request must claim neither. Read only;
    the row keeps file names and counts, never a file's bytes."""
    b64 = getattr(bag, "http_b64_in_target", None)
    if b64 is None:
        return unmeasured(outcomes, MANIFEST, "1", "this flow carries no transport for a file's bytes from inside the "
                                                   "target (bag.http_b64_in_target), so no download was read")
    t0 = time.time()
    # a public tool, with the run's developer token: the MCP endpoint answers 401 to a call without one (the trial pair
    # nt261031x4: "answered HTTP 401 and lists 0 files")
    ok, body, code = await rpc(MANIFEST, {}, jwt=bag.developer_jwt, timeout=30)
    man = parse(body) if isinstance(body, dict) else {}
    files = _rows(man, "files")
    if not (ok and files):
        return tool_row(MANIFEST, outcomes, "1", False, code, int((time.time() - t0) * 1000),
                        f"getDownloadsManifest answered HTTP {code} and lists {len(files)} files", {})
    served: Dict[str, Optional[bytes]] = {}
    not_read: List[str] = []       # V0682 82-SM: why a read was not made (no status came back), said in the row
    for e in files:
        url = str(e.get("url") or "")
        if e.get("available") is False or not url.startswith("/api/v1/downloads/"):
            continue
        st, enc = await b64(url)
        if not st and (enc or "").strip() and (enc or "").strip() not in not_read:
            not_read.append((enc or "").strip())
        try:
            served[url] = base64.b64decode((enc or "").strip(), validate=True) if st == "200" else None
        except (binascii.Error, ValueError):
            served[url] = None
    findings, unread, checked = manifest_findings(files, served)
    ms = int((time.time() - t0) * 1000)
    if not checked:
        return unmeasured(outcomes, MANIFEST, "1", f"no file the manifest lists could be downloaded inside the target "
                                                   f"({', '.join(unread) or 'none listed as available'})"
                                                   + (f": {'; '.join(not_read)}" if not_read else ""))
    tool_row(MANIFEST, outcomes, "1", True, code, ms, None,
             {"files": [str(e.get("filename")) for e in files], "checked": checked, "unread": unread,
              "rendered_per_request": [str(e.get("filename")) for e in files if e.get("rendered_per_request") is True]})
    if findings:
        lc()._bugfind(outcomes, MANIFEST, "1", "getDownloadsManifest: " + "; ".join(findings))


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_onboard_agent_name", "makes": True, "runner": lifecycle_earn_onboard_agent_name},
    {"name": "earn_downloads_as_served", "runner": lifecycle_earn_downloads_as_served},
    {"name": "earn_cicd", "makes": True, "runner": lifecycle_earn_cicd},
    {"name": "earn_org", "makes": True, "runner": lifecycle_earn_org},
    {"name": "earn_support_review", "makes": True, "runner": lifecycle_earn_support_review},
    {"name": "earn_dev_agents", "makes": True, "runner": lifecycle_earn_dev_agents},
]
