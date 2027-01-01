"""89-MT11: the MCP tester's batch 10, the acting tools no check could fault, held by one table and one engine.

The table: every acting tool of the catalogue has a row here, a line here, or stands in today's list of those an earlier
batch holds (KNOWN): a new acting tool with none of the three turns this file red, and so does a name that left the
catalogue. The engine: each way of being wrong (no effect, the effect twice, a wrong value, a change at the other person's,
a refusal that changed something, a refusal that was done, a second call against its promise, the other person or a wrong
sign-in let through) is filed as a fault, and what was not measured is never a pass.
"""
import ast
import asyncio
import copy
import json
import pathlib
import re
from decimal import Decimal

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_ad_compared_acts as A
from agentvault_registry.api_tests.contracts import earned_admin_dev, lifecycle_areas
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, UNKNOWN
from agentvault_registry.mcp.tool_metadata import derive_annotations

MCP = pathlib.Path(A.__file__).resolve().parents[2] / "mcp"
CONTRACTS = pathlib.Path(A.__file__).resolve().parent

# today's acting tools an earlier batch holds against what they did (the catalogue's 408 acting tools less the 143 of the
# list of 26 December); a name joins only with the check that holds it
KNOWN = frozenset("""
acceptComplianceBaseline acceptContract acceptContractFederated acceptOrgInvitation acknowledgeAgentFlag
addSwarmExclusion addTeamMember adminAgoraApproveListing adminCommonsCancelSeason adminCommonsCloseSeason
adminCommonsOpenSeason adminCommonsPaySeason adminCommonsWriteOffAward adminRevokeAttestation agentBuilderGenerate
agentBuilderGenerateTemplate agentBulkExport agentHeartbeat agentRevokeAttestation agreeAcceptanceTest
appendDeploymentLogs applyReputationSignal approveContractCompletion approvePeerRegistry approvePendingEnforcement
assignAgentToOrg authRecover2FA authRefresh authResetPassword authSetNewPassword authValidate2FA authVerifyEmail
authorizePayment blacklistRegistry blockChatPrincipal bulkRefreshAgentCards bulkSuspendAgents buyAgoraLaunch
cancelAccountDeletion cancelAgoraOrder cancelWorkflow castVote changePassword cloneAgent consumeChatApproval
createApiKey createAttestationSchedule createDeveloperApikeyMe createFederationPeer createMalpracticeDispute
createOrganizationTeam createTegPolicy createWebhook createWorkflow createWorkflowTemplate
crossRegistryContractProxy customizeFlare deactivatePeerRegistry decideChatApproval declareAgoraDistribution
deleteAdminAgent deleteBundle deleteFederationLicense deleteFederationPeerSelf deleteMyAgent deleteMyAgentByDev
deleteMyApiKey deleteOauthFederationTrust deleteOrganization deleteOrganizationTeam deletePipeline deleteSpireOrphan
deleteTegPolicy deleteVersion deleteWebhook depositReputationBond disable2FASelf disableDeveloper2FA
disableMyAttestationSchedule disableMyMtls disableWebhookAdmin dismissBundleReport distributeFromFeeCollector
dropBacklogItem enableMtls enableWebhookAdmin engageAgent escalateFundsHold exportAgentDev
federationPolicyUpdateRequest federationRequestAdmission fileAcceptanceVerdict fireCanaryPath
flareCelebrationAcknowledge forceDeveloperPasswordReset forceEmailVerify forceMtlsEnroll forceRegisterAgentCard
forkWorkflowTemplate generateFederationLicense generateInviteCodes giftProvisioning grantFiatFlare
grantSupportReview guildAward guildBid guildCancelOrder guildCrossRegistryBid guildGetOrder guildMyWork
guildOrgAward guildOrgCancel guildOrgPost guildOrgSetRoom guildOrgVerify guildPostOrder guildSetOrderRoom
guildSubmitWork guildVerify importAgent instantiateContractTemplate instantiateWorkflowTemplate
inviteOrganizationMember ironhandEnrollAgent ironhandRevokeAgent liftQuarantine lockUnits logTegDispute
logoutSession markChatRead markContractFailed markNotificationRead moveFlare oauthRevoke patchBundle
patchDeveloperQuota pauseAgentPayouts placeAgoraOrder placeFundsHold pollPeerComplianceNow postWorkflowStepAgain
proposeBacklogItem proposeCodeChange proposeCodeDistributionChange publishWorkflowTemplateVersion
purchaseContractTemplate purchasePipelineTemplate purchaseWorkflowTemplate quarantineRegistry raiseBacklogHand
reactivatePeerRegistry readThread reconcileFiatProvisioning recordAchievement recordAgentOffense
refreshAgentCardDrift regenerateBackupCodes reinstateAgentEnforcement reinstateBroadcast reinstateDeveloper
reinstateOperator rejectFrameInvitation rejectFunding rejectOperatorApplication rejectPeerRegistry
rejectPendingEnforcement releaseContractMilestone releaseFundsHold releasePayment releasePaymentById
removeOrganizationMember removeSwarmExclusion removeTeamMember renewFundsHold replySupportTicket
requestAccountDeletion requestChatApproval resetAgentCredentialsOnboard respondChatRequest restoreBundle
resumeAgentPayouts retractBroadcast revokeApiKey revokeDeveloperApiKeys revokeFederationLicense revokeFiatFlare
revokeInviteCode revokeOperatorAccess revokeSupportReview rotateAgentCredentials rotateAgentSigningKey
rotateMySigningKey runAllDiagnostics runDiagnosticsSubset runForgeEval scheduleBacklogItem sendChatMessage
setEventEmissionPolicy setFederationComplianceEnforcementMode setFlareOverlay setFlareVariant
setForensicFindingState setMyAgentStatus setSwarmScannerSettings settlePayment setup2FA skipWorkflowStep slashAgent
smartSend softDeleteDeveloper startWorkflow submitAttestation submitCommonsWork submitContractMilestone
submitContractWork submitContractWorkFederated submitDispute submitDisputeEvidence submitFundingRequest suspendAgent
suspendDeveloper suspendFederationLicense suspendOperator tallyProposal tegCrossTegFund tegLockDirect
tegReputationSignal tegSystemTransfer tegTreasuryReceive tegUnlockDirect testApiEndpoint testDeveloperWebhookAlt
testWebhook toggleCanaryPath transferAgentOwnership transferUnits triggerDiagnosticAction
triggerEigentrustComputation unassignAgentFromOrg unblockChatPrincipal unlockUnits updateBroadcast updateChatBoard
updateChatProgress updateDeploymentStatus updateDeveloperAdminFlags updateDisputeRuling updateEnforcementPolicy
updateFederationPeer updateMyDeveloperLocation updateMyDeveloperProfile updateNotificationPrefs updateOrganization
updateOrganizationTeam updatePayoutRelock updatePeerSlashConfig updatePipeline updateSlashOrder updateTegPolicy
updateWebhook uploadRegistryCardIcon verify2FA withdrawCodeChange withdrawOrganizationInvitation withdrawTegDispute
""".split())

# acting tools that no check holds yet: each leaves here with its row. The six that came with V0689 after the list of 26 December
# (89-SO, 89-CS) left with 90-MW (V0690_MW below); V0691 91-CH's eight (a round of changes and more time) left with 91-WR
# (V0691_ROUNDS below), 91-IN's two plan tools with their live rows (V0691_PLANS below), 91-BD's three (a changed bid, a
# changed order, questions) with 91-OR (V0691_OPEN below). 91-GL's two wait (a limit test: they move nothing,
# tests/test_limit_tests_91gl_db.py holds them through the routes meanwhile); so do 91-PD's two acts, whose rows come with
# the tester's walks. V0692 92-CN's end of a disputed contract waits too: it needs a contract of the run's own in dispute
# (tests/test_mcp_two_routes_whole_92cn.py holds what the tool sends meanwhile)
WAITING = frozenset("""
startLimitTest actInLimitTest
answerPaymentClaims sayPaymentDelivered
adminResolveContract
""".split())

# V0690 90-RT's acting room tools, held since 90-MV point 1 by the room-door flows of the federation suite, which open every door
# through them and read back what each changed (tests/test_room_doors_fed_90mv.py proves the flows against a stand-in)
ROOM_DOORS = frozenset("openChatRoom joinChatRoom actInChatRoom chatRoomLinks changeChatMessage".split())
KNOWN = KNOWN | ROOM_DOORS

# V0690 90-MW: the six held by earned_ad_v0690_mw, each called once and read back (tests/test_mcp_v0690_mw_90mw.py)
V0690_MW = frozenset("""
adminSignOutAgentEverywhere signOutAgentEverywhere cancelContract createContract refuseContract rejectContractMilestone
""".split())
KNOWN = KNOWN | V0690_MW

# V0691 91-WR: the eight of a round of changes, held by earned_ad_work_rounds, each act read back through another tool and each
# door asked by somebody without the right first (tests/test_mcp_work_rounds_91wr.py)
V0691_ROUNDS = frozenset("""
askContractChanges contractChangesStay contractMoreTime guildAskChanges guildChangesStay guildMoreTime guildOrgAskChanges
guildOrgMoreTime
""".split())
KNOWN = KNOWN | V0691_ROUNDS

# 91-MT: 91-IN's two plan tools, held by earned_ad_chat_plans, each called once by the one it is for after others were refused,
# and read back (tests/test_mcp_earned_chat_plans.py proves the flow against a stand-in)
V0691_PLANS = frozenset("changeChatApproval decideChatPlan".split())
KNOWN = KNOWN | V0691_PLANS


# V0691 91-OR: the three of an open order, held by earned_ad_open_order, each act read back through guildGetOrder and the books,
# and each door asked by somebody without the right first (tests/test_mcp_open_order_91or.py)
V0691_OPEN = frozenset("guildChangeBid guildChangeOrder guildQuestion".split())
KNOWN = KNOWN | V0691_OPEN


def test_the_plan_tools_in_known_are_the_ones_their_flow_calls():
    from agentvault_registry.api_tests.contracts import earned_ad_chat_plans as plans
    assert {t.removeprefix("theprotocol_") for t in (plans.CHANGE, plans.PLAN)} == V0691_PLANS


def test_the_room_tools_in_known_are_called_by_the_flows_that_hold_them():
    from agentvault_registry.api_tests.federation_suite.tests import test_room_doors_v0690_federation as doors
    src = pathlib.Path(doors.__file__).read_text(encoding="utf-8")
    assert doors.DOOR == "tools"
    assert {n for n in ROOM_DOORS if f'_tool(rig, label, "{n}"' in src} == ROOM_DOORS


def test_the_tools_90mw_holds_are_the_ones_its_module_measures():
    from agentvault_registry.api_tests.contracts import earned_ad_v0690_mw as mw
    assert {t.removeprefix("theprotocol_") for t in mw.TOOLS} == V0690_MW


def test_the_tools_91wr_holds_are_the_ones_its_module_measures():
    from agentvault_registry.api_tests.contracts import earned_ad_work_rounds as wr
    assert {t.removeprefix("theprotocol_") for t in wr.TOOLS} == V0691_ROUNDS


def test_the_tools_91or_holds_are_the_ones_its_module_measures():
    from agentvault_registry.api_tests.contracts import earned_ad_open_order as oo
    assert {t.removeprefix("theprotocol_") for t in oo.TOOLS} == V0691_OPEN


def catalogue():
    names = set()
    for p in MCP.glob("*.py"):
        names |= set(re.findall(r'"name": "theprotocol_(\w+)"', p.read_text(encoding="utf-8")))
    return names


def acting(names):
    return {n for n in names if not derive_annotations(n)["readOnlyHint"]}


def uncovered(names):
    """(acting tools with neither a row, a line nor a place in KNOWN or WAITING; names here that are no acting tool any more)"""
    now = acting(names)
    mine = set(A.ROWS) | set(A.LINES)
    return sorted(now - mine - KNOWN - WAITING), sorted((mine | KNOWN | WAITING) - now)


CATALOGUE = catalogue()


def test_every_acting_tool_has_a_row_a_line_or_its_place_in_known():
    assert len(CATALOGUE) >= 800 and len(acting(CATALOGUE)) >= 400, "the catalogue was read (precondition)"
    assert uncovered(CATALOGUE) == ([], [])


def test_the_coverage_check_sees_a_new_tool_and_a_name_that_left():
    """CONTROL: a new acting tool and a row whose tool is gone are both named."""
    new, gone = uncovered((CATALOGUE | {"createMcpTesterProbe"}) - {"approveFunding"})
    assert new == ["createMcpTesterProbe"] and gone == ["approveFunding"]


def test_rows_lines_and_known_do_not_overlap():
    names = [a.name for a in A.TABLE]
    assert len(names) == len(set(names))
    assert not set(names) & set(A.LINES) and not set(names) & KNOWN and not set(A.LINES) & KNOWN
    assert not WAITING & (set(names) | set(A.LINES) | KNOWN), "a tool that has its row leaves WAITING"
    # 143 on 26 December; 90-TL (V0691) took twelve off with their tools (79 to 69 rows, 64 to 62 lines: submitOnboardRegister
    # and cloudOperatorSelfRestart)
    assert len(names) + len(A.LINES) == 131, "the list of 26 December, all of it but the tools that left the list"


def test_a_row_says_who_acts_and_why_it_is_not_measured_here():
    assert [g for i, g in enumerate(a.group for a in A.TABLE) if i == 0 or A.TABLE[i - 1].group != g] == [
        "units", "rights", "makes", "admin"], "the order of the work"
    for a in A.TABLE:
        assert a.who in ("person", "agent", "admin", "public"), a.name
        assert a.word in A.WHY or (a.word == "" and a.name in A.FLOWS), a.name
        assert a.again in ("same", "refused", "new"), a.name
    assert set(A.LINES.values()) <= set(A.LINE_WORDS)


def test_every_built_row_has_its_flow_its_statement_and_what_it_must_say():
    built = {a.name for a in A.TABLE if not a.word}
    assert built == set(A.FLOWS) and built, "a flow for each row without a word, and no flow without a row"
    for name in built:
        a = A.ROWS[name]
        assert a.made and a.after and a.reads in A.STATEMENTS, name
    assert {n for n, a in A.ROWS.items() if a.refused} == set(A.REFUSALS)


def test_the_orders_first_tools_stand_where_the_order_puts_them():
    units = ("claimTegPayouts claimLockPayouts triggerLockPayoutRun tegTreasuryIssue guildOrgDisputePayout "
             "guildOrgEndHeldPayout approveDisputeSettlement rejectDisputeSettlement "
             "closeDisputeSettlement").split()
    assert all(A.ROWS[n].group == "units" for n in units)
    assert all(A.ROWS[n].group == "rights" for n in ("revokeFrame", "federationVetoProposal"))   # 90-TL: two left the list
    # the two rotations are held on the pair torn down after its run: the note names the difference to the list
    assert A.LINES["rotateRegistrySigningKey"] == A.LINES["rotateOperatorPullToken"] == "elsewhere"
    # and the approval of a funding request is held by the funding lifecycle, and its payment by batch 8
    assert A.LINES["approveFunding"] == "elsewhere"


_WEAK = re.compile(r"\b(passes|tolerat\w*|not read back)\b", re.I)


def test_no_elsewhere_line_claims_a_check_that_lets_an_empty_answer_through():
    # 89-MT13: a line says what the other module holds; one that still says an empty answer passes points at a check
    # that was mended (89-MT11, 9f27804a2) or at one that has to be
    weak = {n: w for n, w in A.ELSEWHERE.items() if _WEAK.search(w)}
    assert not weak, weak
    assert _WEAK.search("(an empty list passes)") and _WEAK.search("(the organization is not read back)")


def test_elsewhere_names_a_module_that_names_the_tool():
    for name, where in A.ELSEWHERE.items():
        module = where.split(":", 1)[0]
        src = (CONTRACTS / f"{module}.py").read_text(encoding="utf-8")
        assert f"theprotocol_{name}" in src, (name, module)


# the calls that file an `admin_effect: <tool>` row, or a fault or a skip on one
WRITERS = {"_admin_effect", "effect", "admin_effect_row", "effect_name", "effect_unmeasured", "_private", "write",
           "_record", "fault", "skip", "must_refuse", "_fault", "unsaid", "_bugfind"}
NAMERS = {"_t", "_tool_named", "tool_of"}


def _tools_in(node, names, depth=0):
    """The tools an expression names: a literal, a namer's call, a name bound to either, or a tuple of them."""
    out = set()
    if depth > 6:
        return out
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("theprotocol_"):
        out.add(node.value[len("theprotocol_"):])
    elif isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) in NAMERS:
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            out.add(node.args[0].value.removeprefix("theprotocol_"))
    elif isinstance(node, ast.Name) and node.id in names:
        for value in names[node.id]:
            out |= _tools_in(value, names, depth + 1)
    elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        for e in node.elts:
            out |= _tools_in(e, names, depth + 1)
    return out


def _bind(names, target, value):
    if isinstance(target, ast.Name):
        names.setdefault(target.id, []).append(value)
    elif isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts):
            for a, b in zip(target.elts, value.elts):
                _bind(names, a, b)
        else:
            for a in target.elts:
                _bind(names, a, value)


def _targets(target):
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]


def effect_writes(src):
    """The tools a module files `admin_effect: ` rows for. A name means what the module binds it to, what its function
    assigns it, or, inside a loop's body, every tool the loop's tuple names."""
    tree = ast.parse(src)
    module, found = {}, set()
    for n in tree.body:
        if isinstance(n, ast.Assign):
            for target in n.targets:
                _bind(module, target, n.value)

    def visit(node, names):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            local = {k: list(v) for k, v in names.items()}
            for n in ast.walk(node):
                if isinstance(n, ast.Assign):
                    for target in n.targets:
                        _bind(local, target, n.value)
            for child in node.body:
                visit(child, local)
            return
        if isinstance(node, (ast.For, ast.AsyncFor)):
            inner = {k: list(v) for k, v in names.items() if k not in _targets(node.target)}
            _bind(inner, node.target, node.iter)
            visit(node.iter, names)
            for child in [*node.body, *node.orelse]:
                visit(child, inner)
            return
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) in WRITERS:
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                found.update(_tools_in(arg, names))
        for child in ast.iter_child_nodes(node):
            visit(child, names)

    visit(tree, module)
    return found


def written_elsewhere():
    """{tool of this table: modules that file its `admin_effect: ` row}"""
    root = CONTRACTS.parent
    out = {}
    for f in root.rglob("*.py"):
        if f.resolve() == pathlib.Path(A.__file__).resolve():
            continue
        for tool in effect_writes(f.read_text(encoding="utf-8")) & set(A.ROWS):
            out.setdefault(tool, set()).add(f.stem)
    return out


def test_no_row_of_this_table_is_one_another_module_writes():
    """One writer per row: where another module files a row's `admin_effect: ` row, this flow files none (THEIR_ROW)."""
    found = written_elsewhere()
    assert {t: sorted(m) for t, m in found.items()} == {t: [m] for t, m in A.THEIR_ROW.items()}
    assert {n for n, a in A.ROWS.items() if a.word == "their"} == set(A.THEIR_ROW), "their word, and only theirs"


def test_the_census_sees_each_way_a_row_is_written():
    """CONTROL: a literal, a namer's call, a module constant, a tuple of constants and a loop over pairs are found;
    a maker's call and a tool's own row are not."""
    src = (
        'X = _t("approveFunding")\n'
        'Y, Z = _t("claimTegPayouts"), "theprotocol_claimLockPayouts"\n'
        'async def f(run, bag):\n'
        '    await _private(run, X, {})\n'
        '    run.skip((Y, Z), "why")\n'
        '    await _admin_effect(rpc, parse, "theprotocol_hideBundle", {}, jwt, outcomes)\n'
        '    for tool in ("theprotocol_rateBundle",):\n'
        '        outcomes[tool] = 1\n'
        '    for tool, args in ((_t("revokeFrame"), {}), ("theprotocol_tegTreasuryIssue", {})):\n'
        '        await effect(bag, parse, tool, args, outcomes)\n'
        '    await run.call("createBundle", {})\n'
        '    await step(rpc, parse, "theprotocol_forkBundle", "3", {}, jwt, outcomes)\n'
        '    effect_unmeasured(outcomes, X, "why")\n')
    assert effect_writes(src) == {"approveFunding", "claimTegPayouts", "claimLockPayouts", "hideBundle", "revokeFrame",
                                  "tegTreasuryIssue"}


def _schemas():
    from agentvault_registry.mcp.server import ALL_TOOL_SCHEMAS
    from agentvault_registry.mcp.server_admin import ADMIN_TOOL_SCHEMAS
    return ({s["name"]: s for s in ALL_TOOL_SCHEMAS}, {s["name"]: s for s in ADMIN_TOOL_SCHEMAS})


def test_a_refusal_row_calls_its_bridge_with_every_field_the_tool_requires():
    """A call that misses a field meets the schema (422), which says nothing about who may."""
    public, admin = _schemas()
    a = {"did": "did:theprotocol:a", "agent_jwt": "A", "owner_jwt": "O"}
    b = {"did": "did:theprotocol:b", "agent_jwt": "B", "owner_jwt": "P"}
    for name, make in A.REFUSALS.items():
        row, tool = A.ROWS[name], A.tool_of(name)
        bridge = admin if row.who == "admin" else public
        assert tool in bridge, (name, "not on the bridge its row's sign-in calls")
        args = make(a, b, "tag")
        schema = bridge[tool].get("inputSchema") or {}
        missing = set(schema.get("required") or ()) - set(args)
        assert not missing, (name, missing)
        assert ("agent_jwt" in args) == (row.who == "agent"), name
    assert A.tool_of("approveFunding") in admin and "request_id" in admin[A.tool_of("approveFunding")]["inputSchema"]["required"]


def test_a_made_row_calls_with_every_required_field_and_takes_its_thing_away():
    public, _admin = _schemas()
    a = {"did": "did:theprotocol:a", "agent_jwt": "A", "owner_jwt": "O", "developer_id": 1}
    statements = {name: A.STATEMENTS[A.ROWS[name].reads] for name in A.MAKES}
    for name, make in A.MAKES.items():
        assert A.ROWS[name].who == "person" and not A.ROWS[name].word, name
        for args, tool in ((make.args(a, "m"), A.tool_of(name)), (make.other(a, "m"), A.tool_of(name)),
                           (make.undo[1](a, "id"), A.tool_of(make.undo[0]))):
            required = set((public[tool].get("inputSchema") or {}).get("required") or ())
            assert required <= set(args), (name, tool, required - set(args))
        for key in make.want("m"):
            assert f"'{key}'" in statements[name], (name, key, "a value the statement does not read")
        assert make.args(a, "m") != make.other(a, "m"), "the other person asks for a thing of its own name"
    row = A.ROWS["createVersion"]
    longest = A._mark(type("E", (), {"run": type("R", (), {"tag": "abcdef12"})()})(), row) + "wb"
    assert len(longest) <= 20, "a version's column holds 20 characters"


def test_no_flow_calls_an_operators_own_tool():
    """An operator's run takes this flow (it is in mcp_lifecycles' list): it must never reach a tool that acts on the
    operator itself. The table names some of them bare, for their rows' words; only FLOWS are called."""
    calls = {A.tool_of(n) for n in A.FLOWS} | {A.tool_of(m.undo[0]) for m in A.MAKES.values()}
    assert not calls & F.OPERATOR_SELF_TOOLS
    src = pathlib.Path(A.__file__).read_text(encoding="utf-8")
    assert not [t for t in F.OPERATOR_SELF_TOOLS if f'"{t}"' in src]


def test_the_flow_is_listed_marked_and_in_an_area():
    assert A.LIFECYCLES[0] in earned_admin_dev.LIFECYCLES
    assert A.LIFECYCLES[0]["makes"] is True and A.LIFECYCLES[0]["needs"] == ("target_db",)
    assert lifecycle_areas.area_of("earn_compared_acts") == "7"


def test_the_flow_files_a_row_for_each_word_but_none_where_another_module_writes_it():
    """Without the target's rows the flow measures nothing: every row with a word says it, every row with a flow says
    why it was not run, and the four rows another module writes are left to it."""
    from types import SimpleNamespace
    outcomes = {}
    bag = SimpleNamespace(target_db=None, rpc_admin=None, developer_jwt="none")
    asyncio.run(A.lifecycle_compared_acts(None, lambda body: body, bag, outcomes))
    rows = {A.effect_name(A.tool_of(a.name)) for a in A.TABLE if a.name not in A.THEIR_ROW}
    assert set(outcomes) == rows and A.THEIR_ROW
    assert all(not r.get("healthy") and r.get("skip_reason") for r in outcomes.values())
    assert all("source: the runner injected no way to read the target's rows" in str(outcomes[A.effect_name(A.tool_of(n))])
               for n in A.FLOWS)


def test_an_amount_is_the_same_by_its_value():
    assert A._same("0.5", "0.500000") and A._same("0.5", Decimal("0.5")) and not A._same("0.4", "0.5")
    assert A._same("funded", "funded") and not A._same(None, "") and not A._same(True, "1")


# ── the engine, against a target that is a dictionary ───────────────────────────────────────────────

class Caller:
    def __init__(self, env, jwt):
        self.env, self.jwt = env, jwt

    async def asked(self, name, args):
        self.env.calls.append((self.jwt, name))
        entry = self.env.answers.pop(0) if self.env.answers else (REFUSED, {}, None)
        verdict, answer, change = entry[:3]
        if change:
            change(self.env.db)
        if len(entry) > 3:                                   # 90-MZ: the status the refusal names
            return verdict, answer, entry[3]
        return verdict, answer, "403" if verdict == REFUSED else ("200" if verdict == DONE else "")


class Target(A.Env):
    """The rows of A and B, the books, and what each call answers; faults, skips and passes are counted."""

    def __init__(self, db, effect=None, answers=(), moved=False, judged=True):
        self.db, self.effect, self.answers = db, effect, list(answers)
        self.moved, self.judged_ok = moved, judged
        self.faults, self.skips, self.passes, self.calls = [], [], [], []

    def fault(self, tool, sentence):
        self.faults.append(sentence)

    def skip(self, tools, why):
        self.skips.append(why)

    def passed(self, tool, held):
        self.passes.append(tool)

    def on(self, admin, jwt):
        return Caller(self, jwt)

    async def act(self, caller, tool, args):
        self.calls.append((caller.jwt, "act"))
        answer = self.effect(self.db)
        self.passes.append(tool)
        return True, answer

    async def resting(self, tool, parties):
        return "book"

    async def judged(self, tool, parties, before, moves, legs):
        if not self.judged_ok:
            self.faults.append("the units did not move as asked")
        return self.judged_ok

    async def nothing_moved(self, tool, parties, before, what):
        if self.moved:
            self.faults.append(f"after {what} units moved")
        return not self.moved

    async def snapshot(self, parties):
        return "book"


def _reader(db, key):
    async def read():
        return copy.deepcopy(db[key])
    return read


def _requests():
    return {"a": [{"id": 1, "status": "pending", "approved": None, "tx": None},
                  {"id": 2, "status": "rejected", "approved": None, "tx": None}],
            "b": [{"id": 9, "status": "pending", "approved": None, "tx": None}]}


def _fund(db, approved="0.500000", answer_status="funded", also=None):
    row = db["a"][0]
    row.update(status="funded", approved=approved, tx="tx-1")
    if also:
        also(db)
    return {"id": 1, "status": answer_status, "approved_amount": "0.5"}


APPROVE = A.Act("probeApprove", "units", "admin")
REFUSE = A.ROWS["claimTegPayouts"]


def _approve_case(db, parties=()):
    return A.Case(args={"request_id": 1}, asker="ADMIN", other="P", wrong="AGENT", read=_reader(db, "a"),
                  theirs=_reader(db, "b"), named=lambda ans: ans.get("id"), want={"status": "funded", "approved": "0.5"},
                  present=("tx",), agrees=(("status", "status"), ("approved_amount", "approved")), admin=True,
                  parties=parties)


def _run(target, row, case):
    asyncio.run(A.hold(target, row, case))
    return target


def test_a_right_effect_passes_and_every_refusal_after_it_holds():
    db = _requests()
    t = _run(Target(db, effect=_fund), APPROVE, _approve_case(db, parties=[{"did": "a"}]))
    assert t.faults == [] and t.skips == [] and t.passes == [A.tool_of("probeApprove")]
    assert [c[0] for c in t.calls] == ["ADMIN", "ADMIN", "P", "AGENT"], "act, again, the other person, a wrong sign-in"


@pytest.mark.parametrize("effect, said", [
    (lambda db: {"id": 1, "status": "pending", "approved_amount": None}, "the row it names did not change"),
    (lambda db: _fund(db, also=lambda d: d["a"][1].update(status="funded")), "another of the asker's rows changed"),
    (lambda db: _fund(db, approved="0.400000"), "does not hold what was asked in approved"),
    (lambda db: _fund(db, also=lambda d: d["b"][0].update(status="funded")), "the other person's rows changed"),
    (lambda db: _fund(db, answer_status="pending"), "the answer's status is not what the rows hold"),
    (lambda db: (_fund(db), db["a"][0].update(tx=None))[0], "holds nothing in tx"),
    (lambda db: {"id": 3}, "not once"),
], ids=["no effect", "the effect on a second row", "a wrong value", "a change at the other person's",
        "an answer the rows do not hold", "no payment", "names nothing there"])
def test_each_way_of_being_wrong_is_a_fault(effect, said):
    db = _requests()
    t = _run(Target(db, effect=effect), APPROVE, _approve_case(db))
    assert len(t.faults) == 1 and said in t.faults[0], t.faults
    assert len(t.calls) == 1, "nothing after the fault"


def test_the_effect_twice_where_it_names_one_new_row():
    db = {"a": [{"id": 1, "name": "old"}], "b": []}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  named=lambda ans: ans.get("id"), grows=1, want={"name": "new"})
    made = lambda d: (d["a"].extend([{"id": 2, "name": "new"}, {"id": 3, "name": "new"}]), {"id": 2})[1]
    t = _run(Target(db, effect=made), APPROVE, case)
    assert len(t.faults) == 1 and "the rows grew from 1 to 3, where it names 1 new" in t.faults[0]
    db = {"a": [{"id": 1, "name": "old"}], "b": []}
    case.read, case.theirs = _reader(db, "a"), _reader(db, "b")
    once = lambda d: (d["a"].append({"id": 2, "name": "new"}), {"id": 2})[1]
    assert _run(Target(db, effect=once), APPROVE, case).faults == []


def test_units_that_did_not_move_as_asked_end_the_row():
    db = _requests()
    t = _run(Target(db, effect=_fund, judged=False), APPROVE, _approve_case(db, parties=[{"did": "a"}]))
    assert t.faults == ["the units did not move as asked"] and len(t.calls) == 1


def test_a_refusal_for_every_caller_is_held_and_then_passes():
    db = {"a": {"agent": "active"}, "b": {"agent": "active"}}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  parties=[{"did": "a"}, {"did": "b"}])
    t = _run(Target(db), REFUSE, case)
    assert t.faults == [] and t.skips == [] and t.passes == [A.tool_of("claimTegPayouts")] and len(t.calls) == 4


@pytest.mark.parametrize("answers, moved, said", [
    ([(DONE, {}, None)], False, "it was done, where it is refused for every caller"),
    ([(REFUSED, {}, lambda db: db["a"].update(agent="suspended"))], False, "after the refusal: the asker's rows changed"),
    ([(REFUSED, {}, lambda db: db["b"].update(agent="suspended"))], False, "the other person's rows changed"),
    ([], True, "after the refusal units moved"),
    ([(REFUSED, {}, None), (DONE, {}, None)], False, "a second identical call was taken"),
    ([(REFUSED, {}, None), (REFUSED, {}, None), (DONE, {}, None)], False, "the other person acted on the asker's thing"),
    ([(REFUSED, {}, None)] * 3 + [(DONE, {}, None)], False, "a wrong kind of sign-in was taken"),
    ([(REFUSED, {}, None)] * 3 + [(REFUSED, {}, lambda db: db["a"].update(agent="x"))], False, "after a wrong sign-in"),
], ids=["done", "a refusal that changed the asker's", "a refusal that changed the other's", "a refusal that moved units",
        "the second call taken", "the other person let through", "a wrong sign-in let through",
        "a wrong sign-in refused that changed something"])
def test_a_refusal_that_is_done_or_changes_something_is_a_fault(answers, moved, said):
    db = {"a": {"agent": "active"}, "b": {"agent": "active"}}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  parties=[{"did": "a"}, {"did": "b"}])
    t = _run(Target(db, answers=answers, moved=moved), REFUSE, case)
    assert len(t.faults) == 1 and said in t.faults[0], t.faults
    assert t.passes == []


_MAY_NOT = frozenset({401, 403})


@pytest.mark.parametrize("other, says, faulted", [
    ((REFUSED, {"error": "HTTP 403: Only the owner may"}, None, "403"), "Only the owner may", ""),
    ((REFUSED, {"error": "HTTP 409: already exists"}, None, "409"), "", "refused, but not for who asked (HTTP 409"),
    ((REFUSED, {"error": "HTTP 403: Admin flag required"}, None, "403"), "Only the owner may",
     "refused, but not for who asked (HTTP 403"),
    ((REFUSED, {}, None, ""), "", None),
], ids=["for who asked", "for the state", "another gate's words", "no status named"])
def test_the_other_persons_refusal_counts_only_for_who_asked(other, says, faulted):
    """90-MZ: a row with may_not holds the other person's refusal to those statuses and the door's words; one that names no
    status is not measured. The wrong kind of sign-in keeps the old rule."""
    db = {"a": {"agent": "active"}, "b": {"agent": "active"}}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  may_not=_MAY_NOT, says=says)
    t = _run(Target(db, answers=[(REFUSED, {}, None), (REFUSED, {}, None), other, (REFUSED, {}, None, "422")]), REFUSE, case)
    if faulted == "":
        assert t.faults == [] and t.passes == [A.tool_of("claimTegPayouts")], (t.faults, t.skips)
    elif faulted is None:
        assert t.faults == [] and t.passes == [] and "named no status" in t.skips[0], t.skips
    else:
        assert len(t.faults) == 1 and faulted in t.faults[0] and t.passes == [], t.faults


def test_a_row_without_may_not_keeps_the_old_rule():
    db = {"a": {"agent": "active"}, "b": {"agent": "active"}}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"))
    t = _run(Target(db, answers=[(REFUSED, {}, None)] * 2 + [(REFUSED, {"error": "HTTP 409: x"}, None, "409")]), REFUSE, case)
    assert t.faults == [] and t.passes == [A.tool_of("claimTegPayouts")]


def test_what_was_not_measured_is_never_a_pass():
    db = {"a": {"agent": "active"}, "b": {"agent": "active"}}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"))
    t = _run(Target(db, answers=[(UNKNOWN, {}, None)]), REFUSE, case)
    assert t.faults == [] and t.passes == [] and len(t.skips) == 1 and "not measured" in t.skips[0]
    unread = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=lambda: _none(), theirs=_reader(db, "b"))
    t = _run(Target(db), REFUSE, unread)
    assert t.passes == [] and t.calls == [] and "could not be read before the call" in t.skips[0]


async def _none():
    return None


def test_a_second_call_that_makes_a_second_thing_is_held_to_that():
    new = A.Act("probeNew", "makes", "person", again="new")

    def case(db):
        return A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                      named=lambda ans: ans.get("id"), grows=1, want={"name": "new"})

    def made(d):
        d["a"].append({"id": 2, "name": "new"})
        return {"id": 2}
    for answers, said in (([(DONE, {"id": 3}, None)], "what it names is in the rows 0 times"),
                          ([(DONE, {"id": 2}, None)], "it named the first thing again"),
                          ([(DONE, {"id": 3}, lambda d: d["a"].extend([{"id": 3, "name": "new"}, {"id": 4, "name": "new"}]))],
                           "the rows grew from 2 to 4"),
                          ([(DONE, {"id": 3}, lambda d: (d["a"].append({"id": 3, "name": "new"}), d["b"].append({"id": 8})))],
                           "which makes a second thing: the other person's rows changed"),
                          ([(REFUSED, {}, None)], "was refused")):
        db = {"a": [{"id": 1, "name": "old"}], "b": []}
        t = _run(Target(db, effect=made, answers=answers), new, case(db))
        assert len(t.faults) == 1 and said in t.faults[0], (said, t.faults)
    db = {"a": [{"id": 1, "name": "old"}], "b": []}
    t = _run(Target(db, effect=made, answers=[(DONE, {"id": 3}, lambda d: d["a"].append({"id": 3, "name": "new"}))]),
             new, case(db))
    assert t.faults == [] and t.skips == [] and len(t.calls) == 4


def test_a_second_call_is_held_to_what_the_row_promises():
    same = A.Act("probeSame", "makes", "person", again="same")
    for answers, said in (([(REFUSED, {}, None)], "which it promises to answer, was refused"),
                          ([(DONE, {"id": 7}, None)], "named another thing than the first"),
                          ([(DONE, {"id": 1}, lambda db: db["a"][1].update(status="funded"))],
                           "after the second call: the asker's rows changed")):
        db = _requests()
        t = _run(Target(db, effect=_fund, answers=answers), same, _approve_case(db))
        assert len(t.faults) == 1 and said in t.faults[0], (said, t.faults)
    db = _requests()
    t = _run(Target(db, effect=_fund, answers=[(DONE, {"id": 1}, None)]), same, _approve_case(db))
    assert t.faults == [] and t.skips == []


# ── 89-MT13: what an answer that names nothing names, a change beside the named row, the other person who may ────────

def _names_nothing(answers, made):
    row = A.Act("probeReport", "makes", "person", again="new")
    db = {"a": [{"id": 1, "name": "old"}], "b": []}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  named=lambda ans: A.NEW, grows=1, want={"name": "new"})
    return _run(Target(db, effect=made, answers=answers), row, case)


def _one(d):
    d["a"].append({"id": 2, "name": "new"})
    return {"ok": True}


def test_an_answer_that_names_nothing_names_the_one_row_the_call_made():
    t = _names_nothing([(DONE, {"ok": True}, lambda d: d["a"].append({"id": 3, "name": "new"}))], _one)
    assert t.faults == [] and t.skips == [] and [j for j, _ in t.calls] == ["O", "O", "P", "AGENT"]
    for made, said in ((lambda d: d["a"].extend([{"id": 2, "name": "new"}, {"id": 3, "name": "new"}]) or {},
                        "2 of its rows are new"),
                       (lambda d: {}, "0 of its rows are new"),
                       (lambda d: d["a"].append({"id": 2, "name": "other"}) or {}, "does not hold what was asked in name")):
        t = _names_nothing([(DONE, {"ok": True}, None)], made)
        assert len(t.faults) == 1 and said in t.faults[0], (said, t.faults)
    t = _names_nothing([(DONE, {"ok": True}, None)], _one)
    assert len(t.faults) == 1 and "which makes a second thing: 0 of its rows are new" in t.faults[0], t.faults


def _switch(others, change):
    row = A.Act("probeSwitch", "makes", "person", again="same")
    db = {"a": [{"id": "v1", "is_current": False}, {"id": "v2", "is_current": True}, {"id": "v3", "is_current": False}],
          "b": []}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  named=lambda ans: "v1", want={"is_current": True}, others=others)

    def made(d):
        change(d)
        return {}
    return _run(Target(db, effect=made, answers=[(DONE, {}, None)]), row, case)


def _flip(d):
    d["a"][0]["is_current"], d["a"][1]["is_current"] = True, False


def test_a_change_beside_the_named_row_is_held_to_what_it_must_hold():
    t = _switch({"v2": {"is_current": False}}, _flip)
    assert t.faults == [] and t.skips == [], t.faults
    t = _switch({"v2": {"is_current": False}}, lambda d: d["a"][0].update(is_current=True))
    assert len(t.faults) == 1 and "beside the one it names does not hold what it should in is_current" in t.faults[0]
    t = _switch({}, _flip)
    assert len(t.faults) == 1 and "another of the asker's rows changed" in t.faults[0], t.faults
    t = _switch({"v2": {"is_current": False}}, lambda d: (_flip(d), d["a"][2].update(is_current=True)))
    assert len(t.faults) == 1 and "another of the asker's rows changed" in t.faults[0], t.faults
    t = _switch(lambda answer: {"v2": {"is_current": False}}, _flip)
    assert t.faults == [], "a function of the answer is read like the table it returns"


def test_the_other_person_who_may_do_it_too_is_not_asked_and_the_wrong_sign_in_still_is():
    row = A.Act("probeMay", "makes", "person", again="same")
    db = {"a": [{"id": "x", "n": 0}], "b": []}
    case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                  named=lambda ans: "x", want={"n": 1}, other_may="any developer may")
    t = _run(Target(db, effect=lambda d: d["a"][0].update(n=1) or {}, answers=[(DONE, {}, None)]), row, case)
    assert t.faults == [] and [j for j, _ in t.calls] == ["O", "O", "AGENT"], t.calls
    t = _run(Target(db, effect=lambda d: {}, answers=[(DONE, {}, None), (DONE, {}, None)]), row,
             A.Case(**{**case.__dict__, "other_may": ""}))
    assert t.faults, "without the word the other person is asked again and a call that is done is a fault"


class _Maker:
    """Answers every maker and undo call of a flow, and keeps what each was sent."""

    def __init__(self):
        from types import SimpleNamespace
        self.run, self.calls, self.skips, self.cases = SimpleNamespace(tag="abcdef12"), [], [], []
        self.bag = SimpleNamespace(developer_jwt="ADMIN")     # the admin rows ask as the run's own administrator

    def on(self, admin, jwt):
        keep = self.calls

        class _Call:
            async def call(self, tool, args):
                keep.append((tool, dict(args)))
                return True, {"id": "11111111-2222-3333-4444-555555555555", "version_id": "v-1", "token": "apt_x",
                              "token_id": "t-1"}
        return _Call()

    def skip(self, tools, why):
        self.skips.append(why)

    async def bond(self, party):
        return None

    async def rows(self, *a, **k):
        return []           # a made row reads its rows once more to take away what it made: nothing here


def test_every_flow_calls_every_tool_with_the_fields_it_requires(monkeypatch):
    public, admin = _schemas()
    env = _Maker()

    async def keep(e, row, case):
        e.cases.append((row, case))
    monkeypatch.setattr(A, "hold", keep)
    a = {"did": "did:theprotocol:a", "agent_jwt": "A", "owner_jwt": "O", "developer_id": 1}
    b = {"did": "did:theprotocol:b", "agent_jwt": "B", "owner_jwt": "P", "developer_id": 2}
    for name, flow in A.FLOWS.items():
        asyncio.run(flow(env, A.ROWS[name], a, b))
    assert env.skips == [] and {r.name for r, _ in env.cases} == set(A.FLOWS)
    for row, case in env.cases:
        schemas = admin if case.admin else public
        required = set((schemas[A.tool_of(row.name)].get("inputSchema") or {}).get("required") or ())
        for args in (case.args, case.other_args or case.args, case.wrong_args or case.args):
            assert required <= set(args), (row.name, required - set(args))
    for tool, args in env.calls:
        schema = public.get(A.tool_of(tool)) or admin[A.tool_of(tool)]
        required = set((schema.get("inputSchema") or {}).get("required") or ())
        assert required <= set(args), (tool, required - set(args))


_DOORS_90MZ = {   # 90-MZ: the other person's refusal, as each route words it (read at the source, 2026-12-28)
    "createVersion": ({401, 403}, "require ownership"), "createPipeline": ({401, 403}, "require ownership"),
    "activateVersion": ({401, 403}, "require ownership"), "rollbackVersion": ({401, 403}, "require ownership"),
    "createBundle": ({401, 403, 404}, "not found or not owned by you"), "forkBundle": ({401, 403, 404}, "Bundle not found"),
    "composeBroadcast": ({401, 403}, ""),      # one reason only: the administrators' server signs in no one else
}


def test_each_row_holds_the_other_persons_refusal_to_its_doors_status_and_words(monkeypatch):
    env = _Maker()

    async def keep(e, row, case):
        e.cases.append((row, case))
    monkeypatch.setattr(A, "hold", keep)
    for name, flow in A.FLOWS.items():
        asyncio.run(flow(env, A.ROWS[name], dict(_A), dict(_B)))
    held = {row.name: (set(case.may_not), case.says) for row, case in env.cases if case.may_not is not None}
    assert held == _DOORS_90MZ, held


# ── 89-MT13 point 3: the organization a lifecycle makes, read in its table beside its event ─────────────────────────

def _org_run(lifecycle, row, developer_id="7"):
    from types import SimpleNamespace
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as L
    asked = []

    async def rpc(tool, args, jwt="", timeout=20):
        if tool == "theprotocol_createOrganization":
            return True, {"result": {"id": "org-1", "slug": "s"}}, "201"
        return False, {"result": {"detail": "not in this test"}}, "400"

    async def target_db(sql, params, write=False):
        asked.append((sql, dict(params)))
        return (None, row[1]) if isinstance(row, tuple) else (row, None)

    bag = SimpleNamespace(developer_jwt="d", developer_id=developer_id, target_db=target_db, flow_values={},
                          event_verifier=None)
    outcomes = {}
    asyncio.run(getattr(L, lifecycle)(rpc, lambda body: (body or {}).get("result") or {}, bag, outcomes))
    return asked, outcomes["theprotocol_createOrganization"]


@pytest.mark.parametrize("lifecycle, name", [("lifecycle_organization_full_crud", "phase4-lifecycle-org"),
                                             ("lifecycle_org_team_full_crud", "phase4-lifecycle-team-org")])
def test_the_organization_is_read_in_its_table_beside_its_event(lifecycle, name):
    good = json.dumps({"name": name, "active": True, "owner": 7})
    asked, row = _org_run(lifecycle, good)
    assert row.get("healthy") is True and asked[0][1] == {"id": "org-1"} and "FROM organizations" in asked[0][0]
    for bad, said in ((None, "the organization it names is not in its table"),
                      (json.dumps({"name": name, "active": True, "owner": 8}), "does not hold what was asked in owner"),
                      (json.dumps({"name": name, "active": False, "owner": 7}), "does not hold what was asked in active"),
                      (json.dumps({"name": "x", "active": True, "owner": 7}), "does not hold what was asked in name")):
        _asked, row = _org_run(lifecycle, bad)
        assert row.get("healthy") is False and said in row.get("fail_reason", ""), (said, row.get("fail_reason"))
    _asked, row = _org_run(lifecycle, (None, "no way to the rows"))
    assert row.get("healthy") is True and "not read in its table: no way to the rows" in row.get("read_back", "")
    # a run that does not know its developer's id still holds the name and that it is active
    _asked, row = _org_run(lifecycle, json.dumps({"name": name, "active": True, "owner": 8}), developer_id=None)
    assert row.get("healthy") is True


def _read_back_tools(module) -> set:
    """The tools a module reads back in the target's own table: the third argument of every `_read_back(...)` call."""
    import inspect
    out = set()
    for n in ast.walk(ast.parse(inspect.getsource(module))):
        if (isinstance(n, ast.Call) and (getattr(n.func, "id", None) or getattr(n.func, "attr", None)) == "_read_back"
                and len(n.args) > 2 and isinstance(n.args[2], ast.Constant)):
            out.add(str(n.args[2].value).removeprefix("theprotocol_"))
    return out


def test_each_row_held_by_another_module_is_read_back_in_its_table_where_it_is_written():
    from agentvault_registry.api_tests.contracts import earned_agent_public, mcp_lifecycles
    mods = {"mcp_lifecycles": mcp_lifecycles, "earned_agent_public": earned_agent_public}
    read = {name: _read_back_tools(m) for name, m in mods.items()}
    for name, where in A.THEIR_ROW.items():
        assert name in read[where], (name, where)
    for name in ("createOrganization", "logEnhancedDispute"):
        where = A.ELSEWHERE[name].split(":")[0]
        assert name in read[where], (name, where)
    # control: the reader finds a call it must find, and no call where there is none
    assert _read_back_tools(earned_agent_public) == {"logEnhancedDispute"}
    assert _read_back_tools(lifecycle_areas) == set()


# ── 89-MT13 point 1: the five new flows run end to end against a registry kept in rows here ────────────────────────
# Each one passes against the registry as its routes are written and leaves nothing of its own behind; each one is a
# fault once the product's fault its row exists to find is put in (`broken`).

class _Registry:
    """The routes these flows call, as rows: developers 1 (O, agent A) and 2 (P, agent B), the administrator ADMIN."""

    DEV = {"O": 1, "P": 2}
    AGENT = {"A": ("did:theprotocol:a", 1), "B": ("did:theprotocol:b", 2)}

    def __init__(self, broken=()):
        from types import SimpleNamespace
        self.broken, self.n = set(broken), 0
        self.run, self.bag = SimpleNamespace(tag="abcdef12"), SimpleNamespace(developer_jwt="ADMIN")
        self.agents = [{"did": "did:theprotocol:a", "name": "a", "status": "active", "dev": 1},
                       {"did": "did:theprotocol:b", "name": "b", "status": "active", "dev": 2}]
        self.bundles, self.notices, self.auths, self.bonded = {}, [], {}, set()
        self.faults, self.skips, self.passes = [], [], []

    async def bond(self, party):
        if "no_backstop" in self.broken:
            return "the provider's backstop bond answered HTTP 403: This registry does not backstop bonds"
        self.bonded.add(party["did"])
        return None

    def _id(self, kind):
        self.n += 1
        return f"{kind}-{self.n}"

    def fault(self, tool, sentence):
        self.faults.append(sentence)

    def skip(self, tools, why):
        self.skips.append(why)

    def passed(self, tool, held):
        self.passes.append(tool)

    def on(self, admin, jwt):
        reg = self

        class _Caller:
            async def call(self, tool, args):
                ok, answer = reg.route(A.tool_of(tool).removeprefix("theprotocol_"), args, jwt)[:2]
                return ok, answer

            async def asked(self, name, args):
                got = reg.route(A.tool_of(name).removeprefix("theprotocol_"), args, jwt)
                ok, answer = got[:2]
                code = got[2] if len(got) > 2 else ("200" if ok else "403")    # 90-MZ: a route may name its status
                return (DONE if ok else REFUSED), answer, code
        return _Caller()

    async def act(self, caller, tool, args):
        ok, answer = await caller.call(tool, args)
        if not ok:
            self.faults.append(f"the asker's own call was refused: {answer}")
        return ok, answer

    async def rows(self, tool, sql, **p):
        name = next(k for k, v in A.STATEMENTS.items() if v == sql)
        if name == "agents":
            return sorted(({"id": a["did"], "name": a["name"], "status": a["status"]} for a in self.agents
                           if a["dev"] == p["dev"] and a["status"] != "revoked"), key=lambda r: r["id"])
        if name == "forks":
            return sorted(({"id": i, "name": b["name"], "kind": b["kind"], "from": b["from"]}
                           for i, b in self.bundles.items() if b["dev"] == p["dev"] and b["from"]), key=lambda r: r["id"])
        if name == "notices":
            return [{"id": str(n["id"]), "title": n["title"], "active": n["active"], "email": n["email"]}
                    for n in self.notices if n["target"] == p["dev"]]
        if name == "authorizations":
            return [{"id": i, "status": x["status"], "consumed": x["consumed"], "target": x["target"]}
                    for i, x in self.auths.items() if x["caller"] == p["did"]]
        raise AssertionError(f"no statement {name} here")

    def _agent(self, name, dev):
        did = f"did:theprotocol:{self._id('new')}"
        self.agents.append({"did": did, "name": None if "nameless" in self.broken else name, "status": "active",
                            "dev": dev})
        return did

    def route(self, tool, args, jwt):                                    # noqa: C901 — one route per branch
        dev = self.DEV.get(jwt)
        if tool in ("createAgent", "restoreFromUpload", "createBundle", "forkBundle", "deleteBundle",
                    "deleteMyAgentByDev") and dev is None:
            return False, {"detail": "a developer's sign-in"}
        if tool == "createAgent":
            return True, {"did": self._agent(args["name"], dev)}
        if tool == "restoreFromUpload":
            import base64
            import json as _json
            name = _json.loads(base64.b64decode(args["bundle_b64"]))["agent"]["name"]
            made = [{"did": self._agent(name, dev)} for _ in range(2 if "restores_two" in self.broken else 1)]
            return True, {"success": True, "produced_agents": made}
        if tool == "deleteMyAgentByDev":
            hit = [a for a in self.agents if a["did"] == args["agent_did"] and a["dev"] == dev]
            for a in hit:
                a["status"] = "revoked"
            return bool(hit), {"ok": bool(hit)}
        if tool == "createBundle":
            bid = self._id("bundle")
            self.bundles[bid] = {"name": args["bundle_data"]["name"], "kind": "snapshot", "dev": dev,
                                 "visibility": args["bundle_data"]["visibility"], "from": None}
            return True, {"id": bid}
        if tool == "deleteBundle":
            b = self.bundles.get(args["bundle_id"])
            if not b or b["dev"] != dev:
                return False, {"detail": "Bundle not found"}
            del self.bundles[args["bundle_id"]]
            return True, {"ok": True}
        if tool == "forkBundle":
            b = self.bundles.get(args["bundle_id"])
            if not b or (b["visibility"] == "private" and b["dev"] != dev and "forks_open" not in self.broken):
                if "fork_answers_200" in self.broken:      # the route before V0690 (plan 5b number 18)
                    return True, {"success": False, "errors": ["Bundle not found"], "produced_agents": []}, "200"
                return False, {"detail": "Bundle not found"}, "404"
            child = self._id("bundle")
            did = self._agent("copy", dev)
            self.bundles[child] = {"name": args.get("new_name"), "kind": "snapshot", "dev": dev, "visibility": "private",
                                   "from": None if "no_lineage" in self.broken else args["bundle_id"]}
            return True, {"success": True, "id": child, "forked_bundle_id": child, "produced_agents": [{"did": did}]}
        if tool in ("composeBroadcast", "retractBroadcast"):
            if jwt != "ADMIN" and not (tool == "composeBroadcast" and "anyone_composes" in self.broken):
                return False, {"detail": "admin_support flag required"}
            if tool == "retractBroadcast":
                for n in self.notices:
                    if n["id"] == args["broadcast_id"]:
                        n["active"] = False
                return True, {"ok": True}
            assert isinstance(args.get("target_developer_id"), int), "never a broadcast to every developer"
            self.n += 1
            self.notices.append({"id": self.n, "title": args["title"], "active": True, "target": args["target_developer_id"],
                                 "email": bool(args.get("send_email")) or "mails" in self.broken})
            return True, {"id": self.n}
        if tool in ("authorizePayment", "verifyPayment"):
            agent = self.AGENT.get(args.get("agent_jwt") or jwt)
            if agent is None and not (tool == "verifyPayment" and "developer_verifies" in self.broken):
                return False, {"detail": "an agent's sign-in"}
            if tool == "authorizePayment":
                if args["target_agent_did"] not in self.bonded:          # the route as seen on sbx-alpha, 2026-12-26
                    return False, {"detail": f"{args['target_agent_did']} holds no reputation bond"}
                tid = self._id("auth")
                self.auths[tid] = {"token": f"apt_{tid}", "caller": agent[0], "target": args["target_agent_did"],
                                   "status": "authorized", "consumed": False}
                return True, {"token": f"apt_{tid}", "token_id": tid}
            tid = next(i for i, x in self.auths.items() if x["token"] == args["token"])
            if "not_consumed" not in self.broken:
                self.auths[tid].update(status="consumed", consumed=True)
            return True, {"valid": True, "token_id": tid, "status": self.auths[tid]["status"]}
        raise AssertionError(f"no route {tool} here")


_NEW_FLOWS = ("createAgent", "restoreFromUpload", "forkBundle", "composeBroadcast", "verifyPayment")
_A = {"did": "did:theprotocol:a", "agent_jwt": "A", "owner_jwt": "O", "developer_id": 1}
_B = {"did": "did:theprotocol:b", "agent_jwt": "B", "owner_jwt": "P", "developer_id": 2}


def _flow(name, broken=()):
    reg = _Registry(broken)
    asyncio.run(A.FLOWS[name](reg, A.ROWS[name], dict(_A), dict(_B)))
    return reg


@pytest.mark.parametrize("name", _NEW_FLOWS)
def test_each_new_flow_holds_the_registry_as_its_routes_are_written_and_leaves_nothing_behind(name):
    reg = _flow(name)
    assert reg.faults == [] and reg.skips == [], (reg.faults, reg.skips)
    assert [a["did"] for a in reg.agents if a["status"] != "revoked"] == ["did:theprotocol:a", "did:theprotocol:b"]
    assert reg.bundles == {} and not [n for n in reg.notices if n["active"]]


@pytest.mark.parametrize("name, broken, said", [
    ("createAgent", "nameless", "does not hold what was asked in name"),
    ("restoreFromUpload", "restores_two", "the rows grew from 1 to 3, where it names 1 new"),
    ("restoreFromUpload", "nameless", "does not hold what was asked in name"),
    ("forkBundle", "no_lineage", "the rows grew from 0 to 0, where it names 1 new"),
    ("forkBundle", "forks_open", "the other person acted on the asker's thing"),
    ("forkBundle", "fork_answers_200", "refused, but not for who asked (HTTP 200"),
    ("composeBroadcast", "mails", "does not hold what was asked in email"),
    ("composeBroadcast", "anyone_composes", "the other person acted on the asker's thing"),
    ("verifyPayment", "not_consumed", "does not hold what was asked in consumed, status"),
    ("verifyPayment", "developer_verifies", "a wrong kind of sign-in was taken"),
])
def test_each_new_flow_finds_the_fault_its_row_exists_to_find(name, broken, said):
    reg = _flow(name, broken=(broken,))
    assert len(reg.faults) == 1 and said in reg.faults[0], (said, reg.faults)
    assert reg.bundles == {} and not [n for n in reg.notices if n["active"]], "a fault still takes the run's things away"
    assert [a["did"] for a in reg.agents if a["status"] != "revoked"] == ["did:theprotocol:a", "did:theprotocol:b"]


def test_a_body_that_says_it_was_refused_is_the_refusal_it_is():
    row = A.Act("probeFork", "makes", "person", again="same")
    db = {"a": [], "b": []}
    for refuses, faults in ((lambda ans: ans.get("success") is False, 0), (None, 1)):
        case = A.Case(args={}, asker="O", other="P", wrong="AGENT", read=_reader(db, "a"), theirs=_reader(db, "b"),
                      named=lambda ans: "x", grows=1, body_refuses=refuses)
        db["a"].clear()
        t = Target(db, effect=lambda d: d["a"].append({"id": "x"}) or {}, answers=[
            (DONE, {}, None), (DONE, {"success": False, "errors": ["Bundle not found"]}, None)])
        _run(t, row, case)
        assert len(t.faults) == faults and t.skips == [], (refuses, t.faults, t.skips)
    assert "the other person acted on the asker's thing" in t.faults[0]
    # control: a body that does not say so is still the done call it is
    case = A.Case(**{**case.__dict__, "body_refuses": lambda ans: ans.get("success") is False})
    db["a"].clear()
    t = Target(db, effect=lambda d: d["a"].append({"id": "x"}) or {}, answers=[(DONE, {}, None), (DONE, {"success": True}, None)])
    _run(t, row, case)
    assert len(t.faults) == 1, t.faults


def test_the_payee_is_given_its_bond_before_a_payment_to_it_is_authorized():
    reg = _flow("verifyPayment")
    assert reg.bonded == {"did:theprotocol:b"} and reg.skips == [] and reg.faults == []
    reg = _flow("verifyPayment", broken=("no_backstop",))
    assert reg.faults == [] and len(reg.skips) == 1 and "the payee could not be given its bond" in reg.skips[0], reg.skips
    assert reg.auths == {}, "no payment is authorized to an agent without its bond"


# ── the run's own reads go out signed in: the MCP route refuses a call without a Bearer header (sbx-alpha, 2026-12-26) ──

def _signed_run(monkeypatch, owner_jwt="O"):
    """lifecycle_compared_acts with its two subjects given and every built row a probe: what each probe saw, and the
    held units its snapshot read through a stand-in of the MCP route (no Bearer header: 401, as the route answers)."""
    from types import SimpleNamespace
    from agentvault_registry.api_tests.contracts import earned_ad_compared_money as money
    seen = []

    async def party(own, label):
        return dict(_A, owner_jwt=owner_jwt) if label.endswith("-a") else dict(_B)

    async def rpc(tool, args, jwt="", timeout=30):
        if not jwt:
            return False, {"error": {"code": -32001, "message": "Authentication required. Use OAuth or pass Bearer token."}}, "401"
        if tool.endswith("getPublicRegistryConfig"):
            return True, {"result": {"environment": "sandbox"}}, "200"
        if tool.endswith("getMyBalance"):
            return True, {"result": {"staked_balance": "0"}}, "200"
        return False, {"result": {}}, "400"

    async def probe(env, row, a, b):
        took, mine = await env.run.call("getMyBalance", {"agent_jwt": a["agent_jwt"]})
        seen.append((row.name, env.run.jwt, took and mine.get("staked_balance")))

    async def close():
        return None

    monkeypatch.setattr(money, "_party", party)
    monkeypatch.setattr(A, "sandbox_stated", lambda took, code, body: (True, ""), raising=False)
    import agentvault_registry.api_tests.contracts.earned_agent_public as pub
    monkeypatch.setattr(pub, "sandbox_stated", lambda took, code, body: (True, ""))
    monkeypatch.setattr(A, "FLOWS", {n: probe for n in A.FLOWS})
    monkeypatch.setattr(A.Throwaways, "close", lambda self: close())

    async def target_db(sql, params, write=False):
        return None, "not in this test"
    bag = SimpleNamespace(developer_jwt="ADMIN", target_db=target_db, rpc_admin=rpc, flow_values={}, event_verifier=None)
    asyncio.run(A.lifecycle_compared_acts(rpc, lambda body: (body or {}).get("result") or {}, bag, {}))
    return seen


def test_the_runs_own_reads_go_out_signed_in_as_its_first_subjects_owner(monkeypatch):
    seen = _signed_run(monkeypatch)
    assert seen and {name for name, _, _ in seen} == {a.name for a in A.TABLE if not a.word}
    assert all(jwt == "O" and held == "0" for _, jwt, held in seen), seen[:3]
    # control: the stand-in route refuses a read that carries no header, as the MCP route does
    seen = _signed_run(monkeypatch, owner_jwt="")
    assert seen and all(held is False for _, _, held in seen), seen[:3]




def test_no_row_refused_for_every_caller_sends_a_falsy_value_its_tool_requires():
    # a tool that checks `all(...)` of its fields refuses a 0 or an empty value itself, so the route is never asked (89-MT13 live)
    public, admin = _schemas()
    a, b = dict(_A), dict(_B)
    for name, make in A.REFUSALS.items():
        schema = public.get(A.tool_of(name)) or admin[A.tool_of(name)]
        required = (schema.get("inputSchema") or {}).get("required") or ()
        sent = make(a, b, "abcdef12")
        falsy = [k for k in required if k in sent and sent[k] is not False and sent[k] in (0, "", None)]   # an object may be empty
        assert not falsy, (name, falsy)
