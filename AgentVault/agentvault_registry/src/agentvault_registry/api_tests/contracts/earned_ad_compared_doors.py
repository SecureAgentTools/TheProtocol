"""Nine tools that open or shut something: a webhook and its two switches for an administrator, a team of an organization and
its removal, an invitation, a TEG policy, an attestation and its revocation by an administrator (order 89-MT9).

Each is called first by somebody who may not, and nothing may stand afterwards; then by who may, and what it wrote is read
from the row, or for a policy (which the ledger keeps) from the ledger's own read. Everything made here is the run's own and
is taken away again.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Dict, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_ad_compared_access import _generated, _under
from agentvault_registry.api_tests.contracts.earned_ad_compared_held import _on_admin_bridge
from agentvault_registry.api_tests.contracts.earned_ad_compared_market import _rows
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _party
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, Throwaways, said
from agentvault_registry.api_tests.contracts.zk_v2_attestations import FAIR_MARKUP, submission


def _t(name: str) -> str:
    return "theprotocol_" + name


HOOK, HOOK_OFF, HOOK_ON = _t("createWebhook"), _t("disableWebhookAdmin"), _t("enableWebhookAdmin")
TEAM, DROP_TEAM, INVITE = _t("createOrganizationTeam"), _t("deleteOrganizationTeam"), _t("inviteOrganizationMember")
POLICY = _t("createTegPolicy")
SUBMIT, REVOKE = _t("submitAttestation"), _t("adminRevokeAttestation")
HOOK_TOOLS = (HOOK, HOOK_OFF, HOOK_ON)
ORG_TOOLS = (TEAM, DROP_TEAM, INVITE)
ATTEST_TOOLS = (SUBMIT, REVOKE)
DOOR_TOOLS = HOOK_TOOLS + ORG_TOOLS + (POLICY,) + ATTEST_TOOLS

_EVENT = "agent.updated"
_NO_EVENT = "mcp.tester.no.such.event"

# the secret is compared as its digest: neither the value nor the query carries it anywhere
_HOOK = ("SELECT json_build_object('owner', developer_id, 'url', url, 'events', events, 'active', is_active, "
         "'secret_is', encode(sha256(convert_to(secret, 'UTF8')), 'hex') = :digest)::text "
         "FROM developer_webhooks WHERE id = :id")
_HOOK_ON_FILE = "SELECT json_build_object('active', is_active)::text FROM developer_webhooks WHERE id = :id"
_HOOKS_OF = "SELECT count(*) FROM developer_webhooks WHERE developer_id = :dev"
_TEAM = ("SELECT json_build_object('org', organization_id, 'name', name, 'active', is_active, "
         "'permissions', permissions)::text FROM teams WHERE id = :id")
_TEAMS_NAMED = "SELECT count(*) FROM teams WHERE organization_id = :org AND name = :name"
# 90-MZ: a person without the organization's admin role (routers/organizations.get_organization_with_permission;
# services/org_actor.org_authority for the invitation)
NOT_ITS_ADMIN = "Insufficient permissions"
_TEAM_STANDS = "SELECT count(*) FROM teams WHERE id = :id AND is_active"          # a removal switches the team off
_INVITES = ("SELECT json_agg(json_build_object('email', email, 'role', role, 'status', status, 'by', invited_by, "
            "'open', expires_at > now()))::text FROM organization_invitations WHERE organization_id = :org")
_ATTEST = ("SELECT json_build_object('did', agent_did, 'circuit', circuit_id, 'verified', verified, "
           "'revoked', revoked_at IS NOT NULL)::text FROM attestations WHERE id = CAST(:id AS uuid)")
_ATTESTS_OF = "SELECT count(*) FROM attestations WHERE agent_did = :did AND verified"


async def _count(run: _Run, tool: str, sql: str, **params: Any) -> Optional[int]:
    read, n = await run.db(tool, sql, **params)
    return int(n or 0) if read else None


async def _as(run: _Run, jwt: str, tool: str, args: Dict[str, Any]) -> Tuple[bool, dict]:
    """`_private` under another person's token."""
    mine, run.jwt = run.jwt, jwt
    try:
        return await _private(run, tool, args)
    finally:
        run.jwt = mine


# ── a webhook, and the administrator's two switches ─────────────────────────────────�


async def _webhook(run: _Run, own: Throwaways, dev: dict, other: dict) -> None:
    args = {"url": f"https://example.com/mcp-tester/{run.tag}", "events": [_EVENT], "description": "The MCP tester's own."}
    verdict, _answer, code = await run.asked("createWebhook", {**args, "events": [_NO_EVENT]})
    if not run.must_refuse(HOOK, verdict, code, "a webhook for an event that does not exist was made",
                           "whether a webhook for an unknown event is refused"):
        return run.skip((HOOK_OFF, HOOK_ON), "no webhook was made: the refusal before it did not hold")
    held = await _count(run, HOOK, _HOOKS_OF, dev=dev["developer_id"])
    if held is None:
        return run.skip((HOOK_OFF, HOOK_ON), "no webhook was made: the rows could not be read")
    if held:
        run.fault(HOOK, "the refused request left a webhook behind")
        return run.skip((HOOK_OFF, HOOK_ON), "no webhook of the run's own to switch")
    ok, made = await _private(run, HOOK, args)
    hook = str(made.get("id") or "")
    if not ok or not hook:
        if ok:
            run.fault(HOOK, "it answered 2xx and names no webhook")
        return run.skip((HOOK_OFF, HOOK_ON), "no webhook of the run's own to switch")
    try:
        digest = hashlib.sha256(str(made.get("secret") or "").encode()).hexdigest()
        read, row = await _rows(run, HOOK, _HOOK, id=hook, digest=digest)
        if read:
            row = row or {}
            if row.get("owner") != dev["developer_id"] or row.get("url") != args["url"] or row.get("events") != [_EVENT] \
                    or row.get("active") is not True:
                run.fault(HOOK, "the webhook's row is not what was asked: its owner, address, events or state differ")
            elif not row.get("secret_is"):
                run.fault(HOOK, "the secret it handed out is not the one the deliveries will be signed with")
        await _flip_hook(run, hook)
    finally:
        await run.call("deleteWebhook", {"webhook_id": hook})


async def _flip_hook(run: _Run, hook: str) -> None:
    if getattr(run.bag, "rpc_admin", None) is None:
        return run.skip((HOOK_OFF, HOOK_ON), "the runner injected no administrators' bridge to switch with")
    owner, admin = _on_admin_bridge(run, run.jwt), _on_admin_bridge(run, run.bag.developer_jwt)

    async def active() -> Optional[bool]:
        read, row = await _rows(run, HOOK_OFF, _HOOK_ON_FILE, id=hook)
        return bool(row.get("active")) if read and row else None

    for tool, wanted, later in ((HOOK_OFF, False, (HOOK_ON,)), (HOOK_ON, True, ())):
        name = tool[len("theprotocol_"):]
        # the webhook's own owner is no administrator: this is not the owner's switch
        verdict, answer, code = await owner.asked(name, {"webhook_id": hook})
        if not run.must_refuse(tool, verdict, code, "somebody who is no administrator used the administrator's switch",
                               "whether somebody who is no administrator is refused", MAY_NOT, answer):
            return run.skip(later, "not reached: the switch before it did not hold")
        if await active() is not (not wanted):
            run.fault(tool, "a refused call changed the webhook's state")
            return run.skip(later, "not reached: the switch before it did not hold")
        ok, _answer = await _private(admin, tool, {"webhook_id": hook})
        if not ok:
            return run.skip(later, "not reached: the switch before it was not made")
        now = await active()
        if now is None:
            return run.skip((tool,) + later, "the webhook's row could not be read back")
        if now is not wanted:
            run.fault(tool, f"it answered 2xx and the webhook is still {'active' if now else 'off'}")
            return run.skip(later, "not reached: the switch before it did not hold")


# ── an organization of the run's own: a team, and an invitation ──────────────────────


async def _organization(run: _Run, own: Throwaways, dev: dict, other: dict) -> None:
    _took, org = await run.call("createOrganization", {"name": f"mcp-compared-{run.tag}-doors",
                                                       "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "")
    if not org_id:
        return run.skip(ORG_TOOLS, f"no organization of the run's own could be made ({said(org)})")
    try:
        await _team(run, org_id, other)
        await _invite(run, org_id, dev, other)
    finally:
        await run.call("deleteOrganization", {"org_id": org_id})


async def _team(run: _Run, org_id: str, other: dict) -> None:
    name = f"mcp-doors-{run.tag}"
    args = {"org_id": org_id, "name": name, "description": "The MCP tester's own team."}
    verdict, answer, code = await _under(run, other["access_token"], "createOrganizationTeam", args)
    if not run.must_refuse(TEAM, verdict, code, "somebody outside the organization made a team in it",
                           "whether somebody outside the organization is refused", MAY_NOT, answer, NOT_ITS_ADMIN):
        return run.skip((DROP_TEAM,), "no team was made: the refusal before it did not hold")
    stands = await _count(run, TEAM, _TEAMS_NAMED, org=org_id, name=name)
    if stands is None:
        return run.skip((DROP_TEAM,), "no team was made: the rows could not be read")
    if stands:
        run.fault(TEAM, "the refused request left a team behind")
        return run.skip((DROP_TEAM,), "no team of the run's own to remove")
    ok, made = await _private(run, TEAM, args)
    team = str(made.get("id") or "")
    if not ok or not team:
        if ok:
            run.fault(TEAM, "it answered 2xx and names no team")
        return run.skip((DROP_TEAM,), "no team of the run's own to remove")
    gone = False
    try:
        read, row = await _rows(run, TEAM, _TEAM, id=team)
        if read and (not row or str(row.get("org")) != org_id or row.get("name") != name or row.get("active") is not True):
            run.fault(TEAM, "the team's row is not what was asked: its organization, name or state differ")
        drop = {"org_id": org_id, "team_id": team}
        verdict, answer, code = await _under(run, other["access_token"], "deleteOrganizationTeam", drop)
        if not run.must_refuse(DROP_TEAM, verdict, code, "somebody outside the organization removed a team of it",
                               "whether somebody outside the organization is refused", MAY_NOT, answer, NOT_ITS_ADMIN):
            return
        stands = await _count(run, DROP_TEAM, _TEAM_STANDS, id=team)
        if stands is None:
            return
        if stands != 1:
            return run.fault(DROP_TEAM, "a refused removal removed the team")
        ok, _answer = await _private(run, DROP_TEAM, drop)
        if not ok:
            return
        gone = True
        stands = await _count(run, DROP_TEAM, _TEAM_STANDS, id=team)
        if stands:
            gone = False
            run.fault(DROP_TEAM, "it answered 2xx and the team still stands")
    finally:
        if not gone:
            await run.call("deleteOrganizationTeam", {"org_id": org_id, "team_id": team})


async def _invite(run: _Run, org_id: str, dev: dict, other: dict) -> None:
    email = f"mcp-doors-{run.tag}@fedsuite-probe.dev"
    args = {"org_id": org_id, "email": email, "role": "member"}

    async def invited() -> Optional[list]:
        read, rows = await _rows(run, INVITE, _INVITES, org=org_id)
        return [r for r in rows or [] if r.get("email") == email] if read else None

    verdict, answer, code = await _under(run, other["access_token"], "inviteOrganizationMember", args)
    if not run.must_refuse(INVITE, verdict, code, "somebody outside the organization invited a member into it",
                           "whether somebody outside the organization is refused", MAY_NOT, answer, NOT_ITS_ADMIN):
        return
    rows = await invited()
    if rows is None:
        return
    if rows:
        return run.fault(INVITE, "the refused request left an invitation behind")
    ok, _answer = await _private(run, INVITE, args)
    if not ok:
        return
    rows = await invited()
    if rows is None:
        return
    if len(rows) != 1:
        return run.fault(INVITE, f"it answered 2xx and {len(rows)} invitations stand for the address it was given")
    row = rows[0]
    if row.get("role") != "member" or row.get("status") != "pending" or row.get("by") != dev["developer_id"] \
            or not row.get("open"):
        run.fault(INVITE, f"the invitation's row reads role {row.get('role')!r}, state {row.get('status')!r}"
                          f"{'' if row.get('by') == dev['developer_id'] else ', another inviter'}"
                          f"{'' if row.get('open') else ', already expired'}")


# ── a TEG policy: the ledger keeps it ────────────────────────────────────


async def _policy(run: _Run, own: Throwaways, dev: dict, other: dict) -> None:
    admin = run.bag.developer_jwt
    code = "MT9" + uuid.uuid4().hex[:6].upper()
    args = {"policy_code": code, "policy_name": f"MCP tester {code}", "policy_type": "compliance",
            "description": "The MCP tester's own record; no rule and no reward.", "enforcement_level": "advisory"}

    async def listed() -> Optional[int]:
        st, resp = await _rest(run.bag, run.parse, "GET", "/api/v1/teg/policies", None, as_jwt=admin)
        rows = resp.get("policies") if isinstance(resp, dict) else None
        if st != 200 or not isinstance(rows, list):
            return None
        return sum(1 for r in rows if isinstance(r, dict) and r.get("policy_code") == code)

    verdict, made, status = await _under(run, other["access_token"], "createTegPolicy", args)
    if verdict == DONE and made.get("policy_id"):
        await _under(run, admin, "deleteTegPolicy", {"policy_id": str(made["policy_id"])})
    if not run.must_refuse(POLICY, verdict, status, "an account without the right made a policy",
                           "whether an account without the right is refused", MAY_NOT, made, "Admin flag required"):
        return
    held = await listed()
    if held is None:
        return run.skip((POLICY,), "the policies could not be listed after the refusal")
    if held:
        return run.fault(POLICY, "the refused request left a policy behind")
    pid = ""
    try:
        ok, made = await _as(run, admin, POLICY, args)
        pid = str(made.get("policy_id") or "")
        if not ok:
            return
        if not pid:
            return run.fault(POLICY, "it answered 2xx and names no policy")
        verdict, got, _status = await _under(run, admin, "getTegPolicy", {"policy_id": pid})
        if verdict != DONE:
            return run.skip((POLICY,), "the new policy could not be read back")
        differ = [k for k in ("policy_code", "policy_name", "policy_type", "description", "enforcement_level")
                  if str(got.get(k)).lower() != args[k].lower()]
        if differ or got.get("is_active") is not True:
            run.fault(POLICY, f"the ledger holds another policy than was asked for: {', '.join(differ) or 'not active'}")
    finally:
        if pid:
            await _under(run, admin, "deleteTegPolicy", {"policy_id": pid})


# ── an attestation, and its revocation by an administrator ────────────────────────────


async def _attestation(run: _Run, own: Throwaways, dev: dict, other: dict) -> None:
    a = await _party(own, "prover-d")
    if a.get("why"):
        return run.skip(ATTEST_TOOLS, a["why"])
    proof, why = await _generated(run, a)
    if not proof:
        return run.skip(ATTEST_TOOLS, why)
    args = {**submission(FAIR_MARKUP, proof["proof_bytes_base64"], dict(proof["public_inputs"])), "agent_jwt": a["agent_jwt"]}
    ok, made = await _private(run, SUBMIT, args)
    att = str(made.get("attestation_id") or "")
    if not ok:
        return run.skip((REVOKE,), "no attestation of the run's own to revoke")
    if made.get("status") != "verified" or not att:
        run.fault(SUBMIT, f"the agent's own proof did not verify: status {made.get('status')!r}")
        return run.skip((REVOKE,), "no attestation of the run's own to revoke")
    read, row = await _rows(run, SUBMIT, _ATTEST, id=att)
    if not read:
        return run.skip((REVOKE,), "the attestation's row could not be read")
    row = row or {}
    if row.get("did") != a["did"] or row.get("circuit") != FAIR_MARKUP or row.get("verified") is not True or row.get("revoked"):
        run.fault(SUBMIT, "the attestation's row is not a verified one of this agent and circuit")
        return run.skip((REVOKE,), "no sound attestation to revoke")
    # the same proof a second time is no second attestation
    verdict, _answer, code = await run.asked("submitAttestation", args)
    if not run.must_refuse(SUBMIT, verdict, code, "the same proof was taken a second time",
                           "whether the same proof is refused a second time"):
        return run.skip((REVOKE,), "not reached: the submission did not hold")
    held = await _count(run, SUBMIT, _ATTESTS_OF, did=a["did"])
    if held is not None and held != 1:
        run.fault(SUBMIT, f"the agent holds {held} verified attestations after one submission and one refusal")
    await _revoke(run, att)


async def _revoke(run: _Run, att: str) -> None:
    args = {"attestation_id": att, "reason": "the MCP tester revokes what its own run made"}

    async def revoked() -> Optional[bool]:
        read, row = await _rows(run, REVOKE, _ATTEST, id=att)
        return bool(row.get("revoked")) if read and row else None

    if getattr(run.bag, "rpc_admin", None) is None:
        return run.skip((REVOKE,), "the runner injected no administrators' bridge to revoke with")
    verdict, answer, code = await _on_admin_bridge(run, run.jwt).asked("adminRevokeAttestation", args)   # no administrator
    if not run.must_refuse(REVOKE, verdict, code, "somebody who is no administrator revoked an attestation",
                           "whether somebody who is no administrator is refused", MAY_NOT, answer):
        return
    now = await revoked()
    if now is None:
        return run.skip((REVOKE,), "the attestation's row could not be read after the refusal")
    if now:
        return run.fault(REVOKE, "a refused revocation revoked the attestation")
    ok, _answer = await _private(_on_admin_bridge(run, run.bag.developer_jwt), REVOKE, args)
    if not ok:
        return
    now = await revoked()
    if now is None:
        run.skip((REVOKE,), "the revoked attestation's row could not be read back")
    elif not now:
        run.fault(REVOKE, "it answered 2xx and the attestation is not revoked")


# ── the flow ────────────────────────────────────────────────────


async def lifecycle_compared_doors(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(DOOR_TOOLS, f"accounts and organizations of the run's own are made only where the target itself "
                                    f"states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    try:
        dev = await run.account(DOOR_TOOLS)
        if dev is None:
            return
        other = await own.developer("doors-stranger")
        if other.get("why") or not other.get("access_token"):
            return run.skip(DOOR_TOOLS, other.get("why") or "no second account to be refused")
        for tools, part in ((HOOK_TOOLS, _webhook), (ORG_TOOLS, _organization), ((POLICY,), _policy),
                            (ATTEST_TOOLS, _attestation)):
            try:
                await part(run, own, dev, other)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_compared_doors", "makes": True, "runner": lifecycle_compared_doors, "needs": ("target_db",)}]
