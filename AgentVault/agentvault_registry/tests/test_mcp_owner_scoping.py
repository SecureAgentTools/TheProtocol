"""§MCPTEST30 (2026-10-01) — lifecycle_owner_scoping against a fake registry.

A registry whose routes check ownership must leave every `owner_scoping:` row green; each route seeded with a missing
check (a read that answers another developer with the owner's object, a delete or revoke that acts for a stranger, a
contract read by a non-party agent) must turn exactly its row red with a BUG-FIND; an owner whose own call fails, a
read whose owner holds nothing distinctive, and a run that cannot mint the second developer are NOT MEASURED; and no
row may carry one of the owner's values.
"""
from __future__ import annotations

import asyncio
import re
import json
from datetime import datetime, timedelta, timezone

import pytest

from agentvault_registry.api_tests.contracts import mcp_lifecycles as L
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle.test_flow_mcp_lifecycle import _parse_rpc_result

OWNER, OTHER, SENT, SECOND = "owner-dev-jwt", "other-dev-jwt", "sentinel-agent-jwt", "second-agent-jwt"
TEST_KIND = {"testWebhook": "webhook.test", "testDeveloperWebhookAlt": "test.ping"}   # the kinds the two doors record
SENTINEL_DID = "did:theprotocol:sentinel-0000-1111-2222"
NOW = datetime.now(timezone.utc).isoformat()
OLD = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
OWNER_EMAIL = "owner-runner@test.sandbox"
READS = {   # what the owner's own read answers, per tool
    "getSupportTicketDetail": {"id": "tkt-9001", "subject": "phase-3 ticket 1700000001", "status": "open",
                               "created_at": OLD},
    "getOrganization": {"id": "org-77", "name": "Phase3 Org 1700000002", "slug": "phase3-org-1700000002",
                        "member_count": 1, "updated_at": NOW},
    "listOrganizationMembers": [{"id": 1, "developer_email": OWNER_EMAIL, "role": "owner", "joined_at": OLD}],
    "listOrganizationTeams": [{"id": "team-5", "name": "Phase3 Team 1700000003"}],
    "getOrganizationTeam": {"id": "team-5", "name": "Phase3 Team 1700000003", "members": []},
    "listOrganizationAgents": {"agents": [{"did": SENTINEL_DID, "name": "Sentinel Agent 1700000004"}]},
    "listOrganizationInvitations": {"invitations": []},
    "getOrganizationCicdSummary": {"org_id": "org-77", "deployments": 0, "generated_at": NOW},
    "getBundleManifest": {"bundle_kind": "snapshot", "agent": {"did": SENTINEL_DID, "name": "Sentinel Agent 1700000004"}},
    "downloadBundle": {"content_base64": "UEsDBBQAAAAIAAAAIQBzZWNyZXQtYnVuZGxl", "size": 4096},
    "exportAgentDev": {"agent_did": SENTINEL_DID, "card": {"name": "Sentinel Agent 1700000004"}},
    "getMyCicdVersions": {"agent_did": SENTINEL_DID, "versions": [{"version_id": "ver-1700000005", "tag": "v1"}]},
    "getMyAgentLogs": {"agent_did": SENTINEL_DID, "logs": [{"line": "deployment 1700000006 started"}]},
}
FIXTURES = {"support_ticket_id": "tkt-9001", "organization_id": "org-77", "team_id": "team-5", "bundle_id": "bnd-42",
            "contract_v2_id": "ctr_abc123", "contract_v2_status": "active", "second_agent_jwt": SECOND}
CONTRACT = {"id": "ctr_abc123", "client_did": SENTINEL_DID, "provider_did": "did:theprotocol:provider-3333",
            "title": "phase-3 contract 1700000007", "status": "active"}


def _ok(obj):
    return True, {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(obj)}]}}, "200"


def _refuse(code, msg="Not found"):
    return False, {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": f"Error: HTTP {code}: {msg}"}],
                                                         "isError": True}}, str(code)


class FakeRegistry:
    """Ownership modeled per object; `broken` names the tools whose ownership check is missing."""

    def __init__(self, broken=(), owner_fails=(), mint_fails=False, refuse_as=None, sneak=(), noise=(), kindless=False):
        self.broken, self.owner_fails, self.mint_fails = set(broken), set(owner_fails), mint_fails
        self.noise = set(noise)    # TESTER_NIGHT_20261229.md: the run's own agent fires agent.created between the reads
        self.kindless = kindless   # the deliveries read names no kind
        self.sneak = set(sneak)                  # 90-MZ: refused to the other developer, and done all the same
        self.refuse_as = dict(refuse_as or {})   # 90-MZ: the other developer's first call of a tool refused, for another reason
        self.webhooks, self.keys, self.n = {}, {}, 500
        self.teams, self.orgs = {}, {}
        self.org_members = {"org-77": {7}}
        self.bundle_vis, self.ratings = "private", 0
        self.bundle_gone, self.their_agents = False, 2      # 90-MZ: deleteBundle, restoreBundle
        self.reports, self.db_down = 0, False                # 90-MZ: reportBundle, read in the moderation queue
        self.calls = []

    async def rpc_admin(self, tool, args, jwt="", timeout=30):
        """The admin bridge: the moderation queue (routers/bundles_admin.list_reports), the run's bundle among others."""
        assert tool == "theprotocol_listAdminBundlesReports", tool
        if self.db_down:
            return False, {"error": {"code": -32000, "message": "HTTP 503"}}, 503
        rows = [{"bundle_id": FIXTURES["bundle_id"]}] * self.reports + [{"bundle_id": "bnd-other"}]
        return True, _ok({"reports": rows, "summary": {"open": len(rows)}})[1], 200

    async def mint(self, role):
        if self.mint_fails:
            return {"why": "POST /auth/register answered HTTP 503"}
        return {"access_token": OTHER, "email": f"mcp-throwaway-{role}@throwaway-pl.example.com", "password": "pw",
                "developer_id": "8"}

    async def rpc(self, tool, args, jwt="", timeout=20):
        name = tool.replace("theprotocol_", "")
        self.calls.append((name, jwt))
        if jwt == OTHER and name in self.refuse_as:
            return _refuse(*self.refuse_as.pop(name))
        if name == "getMyDeveloperProfile":
            return _ok({"id": 8 if jwt == OTHER else 7, "email": "x@example.com"})
        if name == "getMyAgentBundles":
            return _ok({"bundles": [{"id": "bnd-42", "visibility": self.bundle_vis, "rating_count": self.ratings}]
                        if jwt == OWNER and not self.bundle_gone else []})
        if name == "getMyAgents" and jwt == OTHER:
            return _ok({"agents": [{"did": f"did:theprotocol:theirs-{i}"} for i in range(self.their_agents)]})
        if name == "restoreBundle":                  # services/bundles.service.restore_bundle: the read rule, in the body
            if jwt != OWNER and self.bundle_vis != "public" and "restoreBundle" not in self.broken:
                if "restoreBundle" in self.sneak:
                    self.their_agents += 1
                return _ok({"success": False, "errors": ["Bundle not found"], "produced_agents": [], "warnings": [],
                            "install_id": None})
            self.their_agents += 1
            return _ok({"success": True, "produced_agents": [{"did": "did:theprotocol:copy-1"}], "errors": []})
        if name == "deleteMyAgentByDev" and jwt == OTHER:
            self.their_agents -= 1
            return _ok({"deleted": True})
        if name == "reportBundle":                   # routers/bundles.report_bundle with the read rate_bundle keeps
            if jwt != OWNER and self.bundle_vis != "public" and "reportBundle" not in self.broken:
                if "reportBundle" in self.sneak:
                    self.reports += 1
                return _refuse(404, "Bundle not found")
            self.reports += 1
            return _ok({"ok": True})
        if name == "deleteBundle":
            if jwt != OWNER and "deleteBundle" not in self.broken:
                if "deleteBundle" in self.sneak:
                    self.bundle_gone = True
                return _refuse(404, "Bundle not found or not yours")
            self.bundle_gone = True
            return _ok({})
        if name == "rateBundle":
            if jwt != OWNER and self.bundle_vis != "public" and "rateBundle" not in self.broken:
                return _refuse(404, "Bundle not found")
            self.ratings += 1
            return _ok({"ok": True})
        if name == "patchBundle":
            if jwt != OWNER and "patchBundle" not in self.broken:
                return _refuse(403, "Not the owner")
            self.bundle_vis = args["updates"].get("visibility", self.bundle_vis)
            return _ok({"id": args["bundle_id"]})
        if name in ("createOrganizationTeam", "createOrganization", "updateOrganizationTeam", "addTeamMember",
                    "deleteOrganizationTeam", "deleteOrganization") or (name == "getOrganizationTeam"
                                                                        and args.get("team_id") in self.teams):
            return self.team_rpc(name, args, jwt)
        if name in READS:
            if jwt == OWNER:
                return _refuse(500, "boom") if name in self.owner_fails else _ok(READS[name])
            return _ok(READS[name]) if name in self.broken else _refuse(404, "Not found")
        if name == "createWebhook":
            self.n += 1
            wid = f"wh-{self.n}"
            self.webhooks[wid] = {"id": wid, "url": args["url"], "description": args.get("description"), "deliveries": [],
                                  "events": list(args["events"]), "is_active": True, "owner": jwt,
                                  "secret": "whsec_" + "s" * 32}
            return _ok({k: v for k, v in self.webhooks[wid].items() if k != "owner"})
        if name in ("getWebhook", "getWebhookDeliveries", "updateWebhook", "deleteWebhook", "testWebhook",
                    "testDeveloperWebhookAlt"):
            w = self.webhooks.get(args.get("webhook_id"))
            if w is None:
                return _refuse(404, "Webhook not found")
            if jwt != w["owner"] and name not in self.broken:
                if name in self.sneak:
                    w["deliveries"].append({"id": "dlv-sneaked", "url": w["url"], "status": "failed",
                                            "event_type": TEST_KIND[name]})
                if name in self.noise:
                    w["deliveries"].append({"id": "dlv-agent", "url": w["url"], "status": "failed",
                                            "event_type": "agent.created"})
                return _refuse(404, "Webhook not found")
            if name == "getWebhook":   # the real read: id, url, events, is_active, ... and no description
                return _ok({k: v for k, v in w.items() if k not in ("owner", "deliveries", "description", "secret")})
            if name == "getWebhookDeliveries":
                rows = [{k: v for k, v in d.items() if k != "event_type"} if self.kindless else d
                        for d in w["deliveries"]]
                return _ok({"deliveries": rows, "total": len(rows)})
            if name in ("testWebhook", "testDeveloperWebhookAlt"):
                w["deliveries"].append({"id": "dlv-1700000008", "url": w["url"], "status": "failed",
                                        "event_type": TEST_KIND[name]})
                return _ok({"delivered": False})
            if name == "updateWebhook":
                for k in ("description", "events"):
                    if k in args:
                        w[k] = args[k]
                return _ok({"id": w["id"]})
            del self.webhooks[w["id"]]
            return _ok({"deleted": True})
        if name == "createApiKey":
            self.n += 1
            self.keys[self.n] = {"id": self.n, "is_revoked": False, "owner": jwt}
            return _ok({"plain_api_key": "avreg_" + "k" * 32, "api_key_info": {"id": self.n, "scopes": ["*"]}})
        if name == "revokeApiKey":
            k = self.keys.get(args.get("key_id"))
            if k is None or (jwt != k["owner"] and name not in self.broken):
                return _refuse(404, "API key not found or not owned by you")
            k["is_revoked"] = True
            return _ok({"revoked": True})
        if name == "deleteMyApiKey":                 # 90-MZ: routers/developers.delete_api_key, a string id
            k = self.keys.get(int(args.get("key_id")))
            if k is None or (jwt != k["owner"] and name not in self.broken):
                if k is not None and name in self.sneak:
                    k["is_revoked"] = True
                return _refuse(404, "API Key not found or not owned by the current user.")
            k["is_revoked"] = True
            return _ok({})
        if name == "getMyApiKeys":
            return _ok({"api_keys": [{"id": k["id"], "is_revoked": k["is_revoked"]} for k in self.keys.values()
                                     if k["owner"] == jwt]})
        if name in ("getContractV2", "getContractById"):
            if args.get("agent_jwt") == SENT:
                return _ok(CONTRACT)
            return _ok(CONTRACT) if name in self.broken else _refuse(403, "Not a party to this contract")
        if name == "requestAccountDeletion":
            return _ok({"scheduled": True})
        return _refuse(404, f"no fake for {name}")

    def team_rpc(self, name, args, jwt):
        """V0508's routes, modeled: the caller's authority is checked on args.org_id; a team BROKEN for the update
        writes first and checks after (a 404 that changed the team), one broken for addTeamMember never checks."""
        if name == "createOrganization":
            self.n += 1
            oid = f"org-{self.n}"
            self.orgs[oid] = jwt
            self.org_members[oid] = {8 if jwt == OTHER else 7}
            return _ok({"id": oid, "name": args["name"]})
        if name == "createOrganizationTeam":
            own = args["org_id"] == "org-77" and jwt == OWNER
            if not own and self.orgs.get(args["org_id"]) != jwt:
                return _refuse(403, "Insufficient permissions")
            self.n += 1
            tid = f"team-{self.n}"
            first = {7} if own else set()
            self.teams[tid] = {"id": tid, "organization_id": args["org_id"], "description": args.get("description"),
                               "member_count": len(first), "members": first}
            return _ok({"id": tid, "name": args["name"]})
        team = self.teams.get(args.get("team_id"))
        caller_admin_of = args.get("org_id") == "org-77" and jwt == OWNER or self.orgs.get(args.get("org_id")) == jwt
        if not caller_admin_of:
            return _refuse(403, "Insufficient permissions")
        if name == "getOrganizationTeam":
            if team is None or team["organization_id"] != args["org_id"]:
                return _refuse(404, "Team not found")
            return _ok({k: v for k, v in team.items() if k != "members"})
        if name == "deleteOrganizationTeam":
            self.teams.pop(args.get("team_id"), None)
            return _ok({"deleted": True})
        if name == "deleteOrganization":
            self.orgs.pop(args.get("org_id"), None)
            return _ok({"deleted": True})
        if team is None:
            return _refuse(404, "Team not found")
        same_org = team["organization_id"] == args["org_id"]
        if name == "updateOrganizationTeam":
            if same_org or "updateOrganizationTeam" in self.broken:
                team["description"] = args.get("description", team["description"])   # the write, then the check
            return _ok({"id": team["id"]}) if same_org else _refuse(404, "Team not found")
        if name == "addTeamMember":
            if not same_org and "addTeamMember" not in self.broken:
                return _refuse(404, "Team not found")
            # V0510: the developer must be a member of the organization the route checked (the PATH's)
            if (int(args["developer_id"]) not in self.org_members.get(args["org_id"], set())
                    and "addTeamMember-outsider" not in self.broken):
                return _refuse(400, "That developer is not a member of this organization")
            team["members"].add(int(args["developer_id"]))
            team["member_count"] = len(team["members"])
            return _ok({"message": "Member added to team successfully"})
        return _refuse(404, "no fake")


class Bag:
    def __init__(self, fake, **extra):
        self.developer_jwt, self.sentinel_jwt, self.sentinel_did = OWNER, SENT, SENTINEL_DID
        self.developer_id = 7
        self.flow_values = {**FIXTURES, **extra}
        self.mint_throwaway, self.dev_login = fake.mint, None
        self.rpc_admin = fake.rpc_admin

    def get(self, key, default=None):
        return self.flow_values[key] if key in self.flow_values else getattr(self, key, default)


def _run(fake, **extra):
    outcomes = {}
    asyncio.run(L.lifecycle_owner_scoping(fake.rpc, _parse_rpc_result, Bag(fake, **extra), outcomes))
    return outcomes


ALL = [t.replace("theprotocol_", "") for t, _ in L.OWNER_SCOPED_READS] + [
    "updateWebhook (another developer's)", "deleteWebhook (another developer's)", *L._WEBHOOK_TESTS,
    *L._KEY_CHECKS, "getContractV2 (a non-party agent)", "getContractById (a non-party agent)",
    *L._TEAM_CHECKS, L._BUNDLE_CHECK, L._RATE_CHECK, L._REPORT_CHECK, L._RESTORE_CHECK, L._DELETE_BUNDLE_CHECK]


def _state(outcomes):
    out = {}
    for k, r in outcomes.items():
        assert k.startswith(L._OWN)
        out[k[len(L._OWN):]] = "ok" if r["healthy"] else ("skip" if r["skip_reason"] else "red")
    return out


def test_a_registry_that_checks_ownership_leaves_every_row_green():
    fake = FakeRegistry()
    st = _state(_run(fake))
    assert set(st) == set(ALL)
    # the invitations list is empty for the owner too: a refusal is still a measured answer, so it passes
    assert all(v == "ok" for v in st.values()), st
    assert not fake.webhooks and all(k["is_revoked"] for k in fake.keys.values()), "cleanup removes what it made"
    assert not fake.teams and not fake.orgs, "the team and the other developer's organization are removed too"
    assert fake.bundle_vis == "private" and fake.ratings == 0


@pytest.mark.parametrize("broken,row", [
    ("getSupportTicketDetail", "getSupportTicketDetail"),
    ("listOrganizationMembers", "listOrganizationMembers"),
    ("getBundleManifest", "getBundleManifest"),
    ("exportAgentDev", "exportAgentDev"),
    ("getWebhook", "getWebhook"),
    ("getWebhookDeliveries", "getWebhookDeliveries"),
    ("updateWebhook", "updateWebhook (another developer's)"),
    ("deleteWebhook", "deleteWebhook (another developer's)"),
    ("testWebhook", "testWebhook (another developer's)"),
    ("testDeveloperWebhookAlt", "testDeveloperWebhookAlt (another developer's)"),
    ("revokeApiKey", "revokeApiKey (another developer's)"),
    ("deleteMyApiKey", "deleteMyApiKey (another developer's)"),
    ("getContractV2", "getContractV2 (a non-party agent)"),
    ("getContractById", "getContractById (a non-party agent)"),
    ("updateOrganizationTeam", "updateOrganizationTeam (another org's admin)"),
    ("addTeamMember", "addTeamMember (another org's admin)"),
    ("patchBundle", "patchBundle (another developer's)"),
    ("rateBundle", "rateBundle (another developer's private bundle)"),
    ("restoreBundle", "restoreBundle (another developer's private bundle)"),
    ("deleteBundle", "deleteBundle (another developer's)"),
    ("reportBundle", "reportBundle (another developer's private bundle)"),
    ("addTeamMember-outsider", "addTeamMember (a developer outside the organization)"),
])
def test_each_missing_ownership_check_reddens_exactly_its_row(broken, row):
    outcomes = _run(FakeRegistry(broken={broken}))
    st = _state(outcomes)
    reds = sorted(k for k, v in st.items() if v == "red")
    assert reds == [row], st
    assert outcomes[L._OWN + row]["fail_reason"].startswith("BUG-FIND: owner scoping")


_WHO_ROWS = [   # 90-MZ: the row, the tool, the door's status and words (each read in its route)
    ("updateWebhook (another developer's)", "updateWebhook", 404, "Webhook not found"),
    ("deleteWebhook (another developer's)", "deleteWebhook", 404, "Webhook not found"),
    ("testWebhook (another developer's)", "testWebhook", 404, "Webhook not found"),
    ("testDeveloperWebhookAlt (another developer's)", "testDeveloperWebhookAlt", 404, "Webhook not found"),
    ("revokeApiKey (another developer's)", "revokeApiKey", 404, "API key not found or not owned by you"),
    ("deleteMyApiKey (another developer's)", "deleteMyApiKey", 404, "API Key not found or not owned by the current user"),
    ("updateOrganizationTeam (another org's admin)", "updateOrganizationTeam", 404, "Team not found"),
    ("addTeamMember (another org's admin)", "addTeamMember", 404, "Team not found"),
    ("patchBundle (another developer's)", "patchBundle", 403, "Not the owner"),
    ("rateBundle (another developer's private bundle)", "rateBundle", 404, "Bundle not found"),
    ("deleteBundle (another developer's)", "deleteBundle", 404, "Bundle not found or not yours"),
    ("restoreBundle (another developer's private bundle)", "restoreBundle", 404, "Bundle not found"),
    ("reportBundle (another developer's private bundle)", "reportBundle", 404, "Bundle not found"),
]


@pytest.mark.parametrize("row,tool,code,words", _WHO_ROWS, ids=[r[1] for r in _WHO_ROWS])
@pytest.mark.parametrize("how", ["another status", "other words"])
def test_a_refusal_for_another_reason_reddens_exactly_its_row(row, tool, code, words, how):
    """90-MZ: a refusal counts only for who asked: the door's status set and its words. A clean refusal for the state (409)
    or another gate's words leaves the thing intact, and is still no proof that the right was asked about."""
    answer = (409, words) if how == "another status" else (code, "rate limit reached, slow down")
    outcomes = _run(FakeRegistry(refuse_as={tool: answer}))
    st = _state(outcomes)
    assert sorted(k for k, v in st.items() if v == "red") == [row], st
    assert outcomes[L._OWN + row]["fail_reason"].startswith(f"refused, but not for who asked (HTTP {answer[0]}: ")


@pytest.mark.parametrize("row,tool,code,words", [r for r in _WHO_ROWS if r[2] == 403], ids=lambda v: str(v)[:20])
def test_a_door_that_does_not_hide_is_not_let_hide(row, tool, code, words):
    """90-MZ: patchBundle answers 403 "Not the owner" and hides nothing: a 404 there, even with its words, is another door."""
    outcomes = _run(FakeRegistry(refuse_as={tool: (404, words)}))
    assert sorted(k for k, v in _state(outcomes).items() if v == "red") == [row]


def test_the_doors_own_refusal_passes_each_row():
    outcomes = _run(FakeRegistry(refuse_as={tool: (code, words) for _, tool, code, words in _WHO_ROWS}))
    assert all(v == "ok" for v in _state(outcomes).values()), _state(outcomes)


def test_no_row_carries_an_owner_value():
    outcomes = _run(FakeRegistry(broken={"getSupportTicketDetail", "getBundleManifest", "getWebhook",
                                         "listOrganizationMembers", "getContractV2"}))
    blob = json.dumps(outcomes, default=str)
    for secret in ("phase-3 ticket 1700000001", OWNER_EMAIL, "Sentinel Agent 1700000004", "whsec_", "avreg_",
                   "phase-3 contract 1700000007", "UEsDBBQAAAAIAAAAIQBzZWNyZXQtYnVuZGxl", "owner-scoping-"):
        assert secret not in blob, secret


def test_an_owner_whose_own_call_fails_proves_nothing():
    st = _state(_run(FakeRegistry(owner_fails={"getOrganization"})))
    assert st["getOrganization"] == "skip" and st["getOrganizationTeam"] == "ok"


def test_an_answer_to_a_stranger_with_nothing_to_compare_is_not_measured():
    # listOrganizationInvitations: the owner's list is empty; a stranger answered 200 cannot be judged from it
    st = _state(_run(FakeRegistry(broken={"listOrganizationInvitations"})))
    assert st["listOrganizationInvitations"] == "skip"


def test_no_second_developer_means_every_row_not_measured():
    outcomes = _run(FakeRegistry(mint_fails=True))
    assert set(_state(outcomes).values()) == {"skip"} and len(outcomes) == len(ALL)
    assert "HTTP 503" in outcomes[L._OWN + "getOrganization"]["skip_reason"]


def test_missing_fixtures_and_an_open_offer_are_named_skips():
    st = _state(_run(FakeRegistry(), bundle_id=None, contract_v2_status="offered"))
    assert st["getBundleManifest"] == "skip" and st["downloadBundle"] == "skip" and st["patchBundle (another developer's)"] == "skip"
    assert st["getContractV2 (a non-party agent)"] == "skip" and st["getContractById (a non-party agent)"] == "skip"


def test_owner_values_carried_ignores_the_question_the_clock_and_enum_words():
    # the clock is read HERE: the rule ignores a timestamp within 15 minutes of the probe, and the module's NOW is as old as the collection
    # (the V0673 build's 43-minute suite reached this test past its minute 15 and failed it; a run measured in the built image)
    now = datetime.now(timezone.utc).isoformat()
    owner = {"id": "org-77", "name": "Phase3 Org 1700000002", "status": "active", "generated_at": now, "n": 5}
    echo = {"id": "org-77", "status": "active", "generated_at": now, "n": 5}
    assert L.owner_values_carried(owner, echo, ["org-77"]) == (0, 1)
    assert L.owner_values_carried(owner, {"name": "Phase3 Org 1700000002"}, ["org-77"]) == (1, 1)
    assert L.owner_values_carried({"created_at": OLD}, {"created_at": OLD}, []) == (1, 1), "an old timestamp is the object's"


def test_the_verdict_on_a_server_error_is_red_not_a_refusal():
    healthy, sentence, ev = L.judge_other_principal("x", "someone", {"a": "owner value 12345"}, False,
                                                    {"_text": "Error: HTTP 500: boom"}, "500", [])
    assert healthy is False and "not refused cleanly" in sentence and ev["other_status"] == 500


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


@pytest.mark.parametrize("tool", ["testWebhook", "testDeveloperWebhookAlt"])
def test_a_test_event_refused_but_delivered_is_a_finding(tool):
    """90-MZ: refused to the other developer, yet the owner's webhook holds one delivery more: BUG-FIND on its row alone."""
    outcomes = _run(FakeRegistry(sneak={tool}))
    st = _state(outcomes)
    row = f"{tool} (another developer's)"
    assert sorted(k for k, v in st.items() if v == "red") == [row], st
    assert "deliveries" in outcomes[L._OWN + row]["fail_reason"]


@pytest.mark.parametrize("tool", ["testWebhook", "testDeveloperWebhookAlt"])
def test_an_agent_made_by_the_run_between_the_two_reads_is_no_finding(tool):
    """TESTER_NIGHT_20261229.md: the owner's webhook listens to agent.created, and the run's own owner made an agent
    between the two reads. Only the test doors' own kinds count: the row stays green, and every other row too."""
    outcomes = _run(FakeRegistry(noise={tool}))
    st = _state(outcomes)
    assert sorted(k for k, v in st.items() if v != "ok") == [], st


@pytest.mark.parametrize("tool", ["testWebhook", "testDeveloperWebhookAlt"])
def test_a_sneaked_test_event_beside_an_agent_of_the_run_is_still_a_finding(tool):
    """The run's own agent.created delivery does not hide the other developer's test event."""
    outcomes = _run(FakeRegistry(sneak={tool}, noise={tool}))
    st = _state(outcomes)
    row = f"{tool} (another developer's)"
    assert sorted(k for k, v in st.items() if v == "red") == [row], st
    m = re.search(r"holds (\d+) deliveries, not (\d+)", outcomes[L._OWN + row]["fail_reason"])
    assert m and int(m.group(1)) == int(m.group(2)) + 1, outcomes[L._OWN + row]["fail_reason"]   # the test event alone


def test_a_deliveries_read_that_names_no_kind_is_not_measured():
    """Without the kind the check cannot tell a test event from the run's own traffic: NOT MEASURED, never green."""
    outcomes = _run(FakeRegistry(kindless=True))
    st = _state(outcomes)
    for row in L._WEBHOOK_TESTS:
        assert st[row] == "skip", st
        assert "NOT MEASURED" in outcomes[L._OWN + row]["skip_reason"]


def test_a_key_deleted_although_refused_is_a_finding():
    """90-MZ: deleteMyApiKey refused to the other developer, yet the owner's key reads revoked: BUG-FIND on its row alone."""
    outcomes = _run(FakeRegistry(sneak={"deleteMyApiKey"}))
    st = _state(outcomes)
    assert sorted(k for k, v in st.items() if v == "red") == ["deleteMyApiKey (another developer's)"], st


def test_a_key_the_revoke_already_ended_leaves_the_delete_not_measured():
    outcomes = _run(FakeRegistry(broken={"revokeApiKey"}))
    st = _state(outcomes)
    assert st["revokeApiKey (another developer's)"] == "red" and st["deleteMyApiKey (another developer's)"] == "skip", st


@pytest.mark.parametrize("tool,row", [("restoreBundle", "restoreBundle (another developer's private bundle)"),
                                      ("deleteBundle", "deleteBundle (another developer's)"),
                                      ("reportBundle", "reportBundle (another developer's private bundle)")])
def test_a_bundle_refused_but_changed_is_a_finding(tool, row):
    """90-MZ: refused to the other developer, yet an agent of theirs appeared or the owner's bundle is gone."""
    outcomes = _run(FakeRegistry(sneak={tool}))
    st = _state(outcomes)
    assert sorted(k for k, v in st.items() if v == "red") == [row], st
    assert outcomes[L._OWN + row]["fail_reason"].startswith("BUG-FIND: owner scoping")


def test_a_restore_let_through_leaves_no_agent_behind():
    fake = FakeRegistry(broken={"restoreBundle"})
    st = _state(_run(fake))
    assert st["restoreBundle (another developer's private bundle)"] == "red" and fake.their_agents == 2


@pytest.mark.parametrize("errors", [["Invalid mode: x"], ["Bundle not found", "and more"], []])
def test_a_restore_refused_in_the_body_for_another_reason_is_not_for_who(errors):
    """90-MZ: the restore's door speaks in its body: success false and the one error "Bundle not found". Any other body
    refusal says nothing about who asked."""
    fake = FakeRegistry()

    async def rpc(tool, args, jwt="", timeout=20, _orig=fake.rpc):
        if tool == "theprotocol_restoreBundle" and jwt == OTHER:
            return _ok({"success": False, "errors": errors, "produced_agents": []})
        return await _orig(tool, args, jwt=jwt, timeout=timeout)
    fake.rpc = rpc
    outcomes = _run(fake)
    row = "restoreBundle (another developer's private bundle)"
    assert sorted(k for k, v in _state(outcomes).items() if v == "red") == [row]
    assert outcomes[L._OWN + row]["fail_reason"].startswith("refused, but not for who asked (HTTP 200: ")


def test_a_report_whose_count_cannot_be_read_is_not_measured():
    fake = FakeRegistry()
    fake.db_down = True
    st = _state(_run(fake))
    assert st["reportBundle (another developer's private bundle)"] == "skip", st
