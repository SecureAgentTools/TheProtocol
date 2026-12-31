"""Chat room roles, an agent's status line and the audit grant reads, each measured on subjects the run makes for itself.

earn_chat_room_roles   a throwaway developer opens a room, seats an agent of its own, sets one role by the owner's route
                       and reads it back through getChatRoomRoles: the holders set, in order, and whom a line naming
                       the role reaches. Nobody speaks in the room, so it is closed (removed) at the end.
earn_agent_presence    a throwaway agent sets its status line (setMyAgentStatus), its own route reads it back, and
                       getOrganizationPresence shows that line for that agent in a throwaway organization.
earn_audit_grants      a throwaway developer gives a second one a grant about their own account; getAuditGrant,
                       listAuditGrantReads and getAuditGrantRead are read from the two sides, the read appears in the
                       grant's log, and the grant is revoked.

Nothing moves value and nothing writes to the target's database: these run wherever a throwaway developer can be made.
Where a subject cannot be made, the tool's row is NOT MEASURED with the reason.
"""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from agentvault_registry.api_tests.contracts.earned_agent_public import _check, _d, _rest
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, refusal_step, step, unmeasured,
)

ROLES = "theprotocol_getChatRoomRoles"
STATUS = "theprotocol_setMyAgentStatus"
PRESENCE = "theprotocol_getOrganizationPresence"
GRANT = "theprotocol_getAuditGrant"
READS = "theprotocol_listAuditGrantReads"
READ = "theprotocol_getAuditGrantRead"

ROLE_LABEL = "release"
STATUS_TTL = 300
ACCOUNT_READ = "account"


def _nm(outcomes: Dict[str, dict], why: str, tools: Dict[str, str]) -> None:
    for tool, tier in tools.items():
        unmeasured(outcomes, tool, tier, why)


# ── what each answer must say (pure: tests/test_mcp_rooms_audit_lifecycles.py feeds them wrong answers) ──────────────


def roles_problem(answer: Any, conv: str, holders: List[str]) -> Optional[str]:
    """getChatRoomRoles on a room with one role: that role, its holders in the order set, and a reach among them."""
    a = _d(answer)
    if a.get("conversation_id") != conv:
        return f"answered for conversation {a.get('conversation_id')!r}, not the room asked for"
    roles = [r for r in a.get("roles") or [] if isinstance(r, dict)]
    if [r.get("role") for r in roles] != [ROLE_LABEL]:
        return f"the room holds one role ({ROLE_LABEL!r}); the answer lists {[r.get('role') for r in roles]}"
    got = [h.get("key") for h in roles[0].get("holders") or [] if isinstance(h, dict)]
    if got != holders:
        return f"the role's holders read {got}, not {holders} (the owner set them, in this order)"
    reaches = roles[0].get("reaches")
    if not isinstance(reaches, list) or not reaches or any(k not in holders for k in reaches):
        return f"a line naming the role reaches {reaches!r}: expected one or more of its holders"
    return None


def status_problem(own: Any, did: str, text: str) -> Optional[str]:
    """The agent's own route after setMyAgentStatus: its line, standing for no longer than it was set for."""
    a = _d(own)
    line = _d(a.get("status"))
    if a.get("agent_did") != did:
        return f"the status route answers for {a.get('agent_did')!r}, not the agent that set the line"
    if line.get("text") != text:
        return f"the status route reads {line.get('text')!r}, not the line just set"
    left = line.get("expires_in_seconds")
    if not isinstance(left, int) or not 0 < left <= STATUS_TTL:
        return f"the line stands for {left!r} seconds; it was set for {STATUS_TTL}"
    return None


def presence_problem(answer: Any, org_id: str, did: str, text: str) -> Optional[str]:
    """getOrganizationPresence: the assigned agent with the line it just set."""
    a = _d(answer)
    if a.get("organization_id") != org_id:
        return f"answered for organization {a.get('organization_id')!r}, not the one asked for"
    agents = [x for x in a.get("agents") or [] if isinstance(x, dict)]
    mine = [x for x in agents if x.get("did") == did]
    if len(mine) != 1:
        return f"the assigned agent appears {len(mine)} time(s) among {len(agents)}"
    if mine[0].get("account_status") != "active":
        return f"the agent reads account_status {mine[0].get('account_status')!r}, not active"
    if _d(mine[0].get("status")).get("text") != text:
        return f"the agent's line reads {_d(mine[0].get('status')).get('text')!r}, not the line it set"
    if a.get("count") != len(agents):
        return f"count says {a.get('count')!r} and {len(agents)} agents are listed"
    return None


def grant_problem(view: Any, gid: str, grantor: int, grantee: int, reads_logged: int) -> Optional[str]:
    """getAuditGrant as the audited side: the grant made, live, with the given number of reads in its log."""
    a = _d(view)
    want = {"id": gid, "scope_kind": "developer", "scope_ref": str(grantor), "grantee_developer_id": grantee,
            "state": "live"}
    wrong = {k: a.get(k) for k, v in want.items() if a.get(k) != v}
    if wrong:
        return f"the grant reads {wrong}, not {({k: want[k] for k in wrong})}"
    log = a.get("reads")
    if not isinstance(log, list) or len(log) != reads_logged:
        return f"its read log holds {len(log) if isinstance(log, list) else log!r} row(s), not {reads_logged}"
    if ACCOUNT_READ not in [r.get("name") for r in a.get("reads_available") or [] if isinstance(r, dict)]:
        return f"a developer grant serves {ACCOUNT_READ!r}; reads_available does not name it"
    return None


def reads_list_problem(answer: Any, gid: str, names_on_grant: List[str]) -> Optional[str]:
    """listAuditGrantReads as the grantee: the same closed list the grant itself names."""
    a = _d(answer)
    if a.get("grant_id") != gid or a.get("scope_kind") != "developer" or a.get("state") != "live":
        return (f"answered grant {a.get('grant_id')!r}, scope {a.get('scope_kind')!r}, state {a.get('state')!r} "
                f"for a live developer grant")
    got = [r.get("name") for r in a.get("reads") or [] if isinstance(r, dict)]
    if got != names_on_grant:
        return f"the reads served are {got}; the grant itself names {names_on_grant}"
    return None


def account_read_problem(answer: Any, gid: str, agent_did: Optional[str]) -> Optional[str]:
    """getAuditGrantRead(account): the grantor's own account, with their agent, and never their e-mail."""
    a = _d(answer)
    if a.get("grant_id") != gid or a.get("read") != ACCOUNT_READ:
        return f"answered read {a.get('read')!r} of grant {a.get('grant_id')!r}, not the one asked for"
    data = _d(a.get("data"))
    if data.get("served_under") != "audit grant":
        return "the account export does not say it was served under an audit grant"
    profile = data.get("profile")
    if not isinstance(profile, dict):
        return "the account export holds no profile"
    if "email" in profile:
        return "the account export served under a grant carries the e-mail address, which a grant never serves"
    if agent_did and agent_did not in [x.get("did") for x in data.get("agents") or [] if isinstance(x, dict)]:
        return "the account export does not list the grantor's own agent"
    return None


def read_log_problem(view: Any, reader: int) -> Optional[str]:
    """The grant's log after one read: that read, by the grantee."""
    log = _d(view).get("reads")
    rows = [r for r in log or [] if isinstance(r, dict)]
    if len(rows) != 1:
        return f"the grant's read log holds {len(rows)} row(s) after one read"
    if rows[0].get("read_name") != ACCOUNT_READ or rows[0].get("reader_developer_id") != reader:
        return (f"the log names read {rows[0].get('read_name')!r} by developer {rows[0].get('reader_developer_id')!r}, "
                f"not {ACCOUNT_READ!r} by the grantee")
    return None


# ── the lifecycles ────────────────────────────────────────────────────────────────────────────────────────────────


async def lifecycle_chat_room_roles(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_chat_room_roles."""
    tools = {ROLES: "2"}
    t = Throwaways(rpc, parse, bag, "room-roles")
    conv, djwt = "", ""
    try:
        d = await t.developer("room-roles")
        a = await t.agent(d)
        if d.get("why") or a.get("why"):
            return _nm(outcomes, f"no developer and agent of the run's own: {d.get('why') or a.get('why')}", tools)
        djwt, ajwt = d["access_token"], a["agent_jwt"]
        st, room = await _rest(bag, parse, "POST", "/api/v1/chat/rooms",
                               {"title": f"mcp-fixture room roles {secrets.token_hex(4)}", "join_rule": "invited"},
                               as_jwt=djwt)
        conv = str(_d(room).get("conversation_id") or "")
        if not conv:
            return _nm(outcomes, f"no room of the run's own could be opened (HTTP {st})", tools)
        # a member goes by its principal key; an agent's carries its DID in lower case (services/chat_service.principal_key)
        holders = [f"dev:{int(d['developer_id'])}", f"agt:{a['did'].lower()}"]
        st_i, _inv = await _rest(bag, parse, "POST", f"/api/v1/chat/rooms/{conv}/act",
                                 {"action": "invite", "member": f"agt:{a['did']}"}, as_jwt=djwt)
        st_j, _join = await _rest(bag, parse, "POST", f"/api/v1/chat/rooms/{conv}/join", {}, as_jwt=ajwt)
        if st_i != 200 or st_j != 200:
            return _nm(outcomes, f"the run's agent could not be seated (invite HTTP {st_i}, join HTTP {st_j})", tools)
        st_r, _set = await _rest(bag, parse, "PUT", f"/api/v1/chat/conversations/{conv}/roles/{ROLE_LABEL}",
                                 {"holders": holders}, as_jwt=djwt)
        if st_r != 200:
            return _nm(outcomes, f"the role could not be set by the room's owner (HTTP {st_r})", tools)
        ok, got = await step(rpc, parse, ROLES, "2", {"conversation_id": conv}, djwt, outcomes)
        if ok:
            _check(outcomes, ROLES, roles_problem(got, conv, holders))
        s = await t.developer("room-roles-stranger")
        if not s.get("why"):
            await refusal_step(rpc, parse, ROLES, "2", {"conversation_id": conv}, s["access_token"], outcomes,
                               "a room the caller is no member of", codes=(403, 404))
    finally:
        if conv:
            await _rest(bag, parse, "DELETE", f"/api/v1/chat/conversations/{conv}/roles/{ROLE_LABEL}", as_jwt=djwt)
            st_c, _c = await _rest(bag, parse, "POST", f"/api/v1/chat/rooms/{conv}/close", {}, as_jwt=djwt)
            if st_c != 200:          # someone spoke in it: archived, which takes it out of the lists and the owner's cap
                await _rest(bag, parse, "POST", f"/api/v1/chat/rooms/{conv}/act", {"action": "archive"}, as_jwt=djwt)
        await t.close()


async def lifecycle_agent_presence(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_agent_presence."""
    tools = {STATUS: "2", PRESENCE: "2"}
    t = Throwaways(rpc, parse, bag, "presence")
    org_id, djwt = "", ""
    try:
        d = await t.developer("presence")
        a = await t.agent(d)
        if d.get("why") or a.get("why"):
            return _nm(outcomes, f"no developer and agent of the run's own: {d.get('why') or a.get('why')}", tools)
        djwt, ajwt = d["access_token"], a["agent_jwt"]
        text = f"mcp-fixture presence {secrets.token_hex(6)}"
        ok, got = await step(rpc, parse, STATUS, "2", {"text": text, "ttl_seconds": STATUS_TTL}, ajwt, outcomes)
        if ok:
            st, own = await _rest(bag, parse, "GET", "/api/v1/agents/me/status", as_jwt=ajwt)
            _check(outcomes, STATUS, status_problem(own, a["did"], text) if st == 200
                   else f"the agent's own status route answered HTTP {st} after the line was set")
        ok_o, org, code = await rpc("theprotocol_createOrganization", {
            "name": f"mcp-fixture-presence-{secrets.token_hex(4)}",
            "description": "The MCP tester's organization: deleted after its run."}, jwt=djwt, timeout=60)
        made = _d(parse(org)) if ok_o else {}
        org_id = str(made.get("id") or "")
        if not org_id:
            return _nm(outcomes, f"no organization of the run's own (HTTP {code})", {PRESENCE: "2"})
        ok_a, _x, code_a = await rpc("theprotocol_assignAgentToOrg", {"org_id": org_id, "agent_did": a["did"]},
                                     jwt=djwt, timeout=60)
        if not ok_a:
            return _nm(outcomes, f"the run's agent could not join its organization (HTTP {code_a})", {PRESENCE: "2"})
        ok, got = await step(rpc, parse, PRESENCE, "2", {"org_id": org_id}, djwt, outcomes)
        if ok:
            _check(outcomes, PRESENCE, presence_problem(got, org_id, a["did"], text))
        s = await t.developer("presence-stranger")
        if not s.get("why"):
            await refusal_step(rpc, parse, PRESENCE, "2", {"org_id": org_id}, s["access_token"], outcomes,
                               "an organization the caller does not belong to", codes=(403, 404))
    finally:
        if org_id:
            try:
                await rpc("theprotocol_deleteOrganization", {"org_id": org_id}, jwt=djwt, timeout=60)
            except Exception:  # noqa: BLE001 — cleanup is never a finding
                pass
        await t.close()


async def lifecycle_audit_grants(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_audit_grants."""
    tools = {GRANT: "3", READS: "3", READ: "3"}
    t = Throwaways(rpc, parse, bag, "audit-grant")
    gid, djwt = "", ""
    try:
        d = await t.developer("audit-grantor")
        g = await t.developer("audit-grantee")
        if d.get("why") or g.get("why"):
            return _nm(outcomes, f"no two developers of the run's own: {d.get('why') or g.get('why')}", tools)
        a = await t.agent(d)
        djwt, gjwt = d["access_token"], g["access_token"]
        st, made = await _rest(bag, parse, "POST", "/api/v1/audit-grants", {
            "scope_kind": "developer", "grantee_developer_id": g["developer_id"], "expires_in_days": 1,
            "purpose": "The MCP tester's grant: made for one run and revoked after it."}, as_jwt=djwt)
        gid = str(_d(made).get("id") or "")
        if st != 201 or not gid:
            said = str(_d(made).get("detail") or _d(made).get("error") or "")[:120]
            return _nm(outcomes, f"no audit grant could be issued (HTTP {st}: {said})", tools)
        names: List[str] = []
        ok, view = await step(rpc, parse, GRANT, "3", {"grant_id": gid}, djwt, outcomes)
        if ok:
            _check(outcomes, GRANT, grant_problem(view, gid, d["developer_id"], g["developer_id"], 0))
            names = [r.get("name") for r in _d(view).get("reads_available") or [] if isinstance(r, dict)]
        ok, listed = await step(rpc, parse, READS, "3", {"grant_id": gid}, gjwt, outcomes)
        if ok:
            _check(outcomes, READS, reads_list_problem(listed, gid, names))
        await refusal_step(rpc, parse, READS, "3", {"grant_id": gid}, djwt, outcomes,
                           "a grant the caller does not hold", codes=(404,))
        ok, served = await step(rpc, parse, READ, "3", {"grant_id": gid, "read_name": ACCOUNT_READ}, gjwt, outcomes)
        if ok:
            problem = account_read_problem(served, gid, a.get("did"))
            if problem is None:                      # the effect of a served read: its row in the grant's own log
                st_l, after = await _rest(bag, parse, "GET", f"/api/v1/audit-grants/{gid}", as_jwt=djwt)
                problem = (read_log_problem(after, g["developer_id"]) if st_l == 200
                           else f"the grant could not be read back after the read (HTTP {st_l})")
            _check(outcomes, READ, problem)
        st_x, _r = await _rest(bag, parse, "POST", f"/api/v1/audit-grants/{gid}/revoke",
                               {"reason": "the MCP tester's run ended"}, as_jwt=djwt)
        if st_x == 200:
            gid = ""
            await refusal_step(rpc, parse, READ, "3",
                               {"grant_id": str(_d(made).get("id")), "read_name": ACCOUNT_READ}, gjwt, outcomes,
                               "a read under a revoked grant", codes=(403,), text="revoked")
    finally:
        if gid:
            await _rest(bag, parse, "POST", f"/api/v1/audit-grants/{gid}/revoke",
                        {"reason": "the MCP tester's run ended"}, as_jwt=djwt)
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_chat_room_roles", "makes": True, "runner": lifecycle_chat_room_roles},
    {"name": "earn_agent_presence", "makes": True, "runner": lifecycle_agent_presence},
    {"name": "earn_audit_grants", "makes": True, "runner": lifecycle_audit_grants},
]
