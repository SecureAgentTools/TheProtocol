"""Batch 10 of the MCP tester (order 89-MT11): a tool that changes something does it once, for the asker, and nowhere else.

The acting tools that no check could fault (the list of 26 December) stand in one table, TABLE; one engine, hold(), holds a
row: read, act, read again (what the tool names stands in the rows once, with the values asked; the rows grew by exactly
what it names; nothing else of the asker's and nothing of the other person's changed; where units move, both accounts at
the ledger to the last digit and the event in the store); the same call a second time (the same answer and nothing new, or
a refusal: the row says which); the other person on the asker's thing, then a wrong kind of sign-in (refused, the rows as
they were). A tool refused for every caller is held as that refusal and as nothing read changing. A refusal is one of
three answers: done, refused, not measured.

A row the run cannot make for itself says why in one word (WHY). What is not in this batch has a line (LINES): what stops,
resets or restarts something for the whole registry ("registry"), what only reads although the name rule takes it for an
act ("reads"), and what an earlier batch already holds against its rows (ELSEWHERE, by module). The order of the work:
units, rights, what a person or an agent makes or changes, the administrator's.

Every subject is the run's own. No password, token, key or private value is kept: a row keeps the answer's shape and a
sentence of ours, also when it fails.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, MAY_NOT_OR_HIDDEN, not_for_who
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, Throwaways, effect_name, lc, said

PREFIX = "theprotocol_"


def tool_of(name: str) -> str:
    return name if name.startswith(PREFIX) else PREFIX + name


# ── the table ───────────────────────────────────────────────────────────

WHY = {
    "peer": "needs a second network or a peer registry of the run's own",
    "operator": "needs an operator of the run's own",
    "supply": "it raises the supply of units, which cannot be taken back: only on a target torn down after its run",
    "everyone": "it acts for every account of the registry at once (today's payout on locked units), never for a subject "
                "of the run's own",
    "standing": "what it makes stays on the record and cannot be taken back: only on a target torn down after its run",
    "payment": "needs a payment from outside",
    "mail": "sends mail to the account's address",
    "outside": "calls an address outside the registry",
    "season": "needs a commons season the run cannot make",
    "credential": "its answer is a credential the run must not hold",
    "listing": "needs a market listing, which charges a fee and makes an organization treasury",
    "unpaid": "no achievement pays units here (each reward's payout is 0 on the sandbox and on EU, read 2026-12-26), so "
              "a claim has nothing to move and the run cannot make a reward that pays without changing the registry",
    "unlock": "a fresh account has unlocked no title (only the contributor track grants one), so the run can equip none "
              "but the empty one",
    "their": "another module writes its row (one writer per row) and reads its effect in the target's own table there: "
             "THEIR_ROW names the module",
}
LINE_WORDS = {
    "registry": "stops, resets, restarts or runs something for the whole registry: not in this batch",
    "reads": "changes nothing, although the name rule takes it for an act",
    "elsewhere": "an earlier batch holds it against its rows (ELSEWHERE names where); the static count of 26 December "
                 "could not read that module's table",
    "proxy": "a generic request: what it does is what it is asked",
}


@dataclass(frozen=True)
class Act:
    name: str
    group: str              # units, rights, makes, admin: the order of the work
    who: str                # person, agent, admin, public: the sign-in the tool takes
    word: str = ""          # why the run does not measure it here (WHY); "" when a flow holds it
    refused: bool = False   # refused for every caller: held as that refusal and as nothing read changing
    again: str = "refused"  # a second identical call: "refused", "same" (the same answer, nothing new) or "new" (a
                            # second thing, as a tool without a key makes one: the note names that difference)
    made: str = ""          # what the flow makes for it first
    reads: str = ""         # the statement that reads the thing it changes (a key of STATEMENTS)
    after: str = ""         # what that statement must say afterwards


def _rows_of(group: str, text: str) -> Tuple[Act, ...]:
    out = []
    for line in text.strip().splitlines():
        name, who, kind = line.split()
        word = "" if kind in ("row", "refused") else kind
        out.append(Act(name, group, who, word, refused=kind == "refused"))
    return tuple(out)


_REFUSED_ROW = {"made": "two agents of the run's own, nothing else", "reads": "subject",
                "after": "as before, the books of both too: it is refused for every MCP caller"}
DETAILS: Dict[str, Dict[str, str]] = {
    "createVersion": {"made": "agent A", "reads": "versions",
                      "after": "one version more, the one the answer names, with the version and notes asked, not current"},
    "activateVersion": {"made": "agent A and one version of it (createVersion)", "reads": "versions", "again": "same",
                        "after": "the version named is the current one; nothing else of A's changed"},
    "createPipeline": {"made": "agent A", "reads": "pipelines",
                       "after": "one pipeline more, the one the answer names, with the name asked, triggered by hand"},
    "rollbackVersion": {"made": "agent A, two versions of it, the second made current", "reads": "versions",
                        "again": "same", "after": "the first version is current again and the second is not; nothing "
                                                  "else of A's changed"},
    "rateBundle": {"made": "a bundle of A's developer (createBundle)", "reads": "ratings", "again": "same",
                   "after": "one rating more, A's, with the stars and comment asked, and the bundle's sum and count "
                            "say it; the other person, who cannot read the private bundle, is refused"},
    "reportBundle": {"made": "a bundle of A's developer (createBundle)", "reads": "reports", "again": "new",
                     "after": "one report more, A's, with the reason and comment asked; a second call files a second "
                              "one; any signed-in developer may report a bundle whose id they know, so the other "
                              "person is not asked"},
    "createAgent": {"made": "nothing: A's developer makes a second agent (its first holds the grant)", "reads": "agents",
                    "again": "new", "after": "one agent more of A's developer, the one the answer names, with the name "
                                             "asked; a second call makes a second one; any verified developer makes "
                                             "agents of their own, so the other person is not asked; taken away after"},
    "restoreFromUpload": {"made": "nothing: an upload of one agent's export, named by the run", "reads": "agents",
                          "again": "new", "after": "one agent more of A's developer, the one the answer names, with the "
                                                   "name uploaded; a second call makes a second one; the other person "
                                                   "restores into agents of their own, so is not asked; taken away after"},
    "forkBundle": {"made": "a bundle of A's developer (createBundle)", "reads": "forks", "again": "new",
                   "after": "one fork more of A's developer, the child bundle the answer names, of the bundle asked, "
                            "with the name asked; a second call makes a second one; the other person, who cannot read "
                            "the private bundle, is refused (its answer says success false); forks and their agents "
                            "taken away after"},
    "composeBroadcast": {"made": "nothing: a direct notice to A's developer alone, never to every developer",
                         "reads": "notices", "again": "new",
                         "after": "one notice more to A's developer, the one the answer names, with the title asked, "
                                  "active, no mail; a second call makes a second one; retracted after"},
    "verifyPayment": {"made": "a payment A authorizes to B (authorizePayment, nothing held or moved)",
                      "reads": "authorizations", "again": "same",
                      "after": "the authorization the answer names is consumed, to B; a second call answers the same "
                               "and changes nothing; the token is its bearer's proof, so the other person is not "
                               "asked; a developer's sign-in is refused"},
    "createBundle": {"made": "agent A", "reads": "bundles", "again": "new",
                     "after": "one bundle more of A's developer, the one the answer names, with the name, kind and "
                              "checksum the answer gives; a second call makes a second one"},
    **{n: _REFUSED_ROW for n in (
        "claimTegPayouts claimLockPayouts resolveTegDispute blockFederationAgent unblockFederationAgent "
        "federationCliAudit ironhandRegisterAgentProxy ironhandDeleteAgentProxy federationSlashRequest "
        "federationSyncRequest").split()},
}

_TABLE = (
    *_rows_of("units", """
claimTegPayouts person refused
claimLockPayouts agent refused
resolveTegDispute agent refused
triggerLockPayoutRun admin everyone
tegTreasuryIssue admin supply
guildOrgDisputePayout agent peer
guildOrgEndHeldPayout agent peer
approveDisputeSettlement person peer
rejectDisputeSettlement person peer
closeDisputeSettlement person peer
tegCrossRegistryTransferDirect agent peer
crossTegBalanceSync agent peer
claimPendingAchievements person unpaid
unlockReputationBond person standing
verifyPayment agent row
refundFiatPurchase admin payment
replayFiatPurchase admin payment
resendFiatMagicLink admin payment
"""),
    *_rows_of("rights", """
blockFederationAgent admin refused
unblockFederationAgent admin refused
federationCliAudit admin refused
ironhandRegisterAgentProxy admin refused
ironhandDeleteAgentProxy admin refused
federationSlashRequest person refused
federationSyncRequest agent refused
revokeFrame admin peer
federationSlashConfirmation person peer
oauthTokenExchange person peer
federationProposeRaise agent peer
federationVoteProposal agent peer
federationVetoProposal admin peer
createFrameInvitation admin peer
approveFrameInvitation admin peer
finalizeFrameInvitation admin peer
finalizeRetryFrameInvitation admin peer
completeAdmission admin peer
approveOperatorApplication admin operator
activateOperator person operator
requestSelfRevocation person operator
adminGetDeveloperToken admin credential
"""),
    *_rows_of("makes", """
createBundle person row
forkBundle person row
rateBundle person row
reportBundle person row
restoreFromUpload person row
createVersion person row
activateVersion person row
rollbackVersion person row
createPipeline person row
triggerDeployment person outside
relayAction person outside
createProposal agent standing
submitSupportTicket person standing
equipTitle person unlock
equipFlare person payment
unequipFlare person payment
selectFlare person payment
setFlareCornerVariant person payment
createAgent person row
authForgotPassword public mail
authResendVerification public mail
createAgoraListing person listing
reverifyAttestation person standing
castCommonsBallot agent season
openCodeChangeBallot agent standing
reviewCodeChange agent standing
voteCodeDistributionChange agent standing
createTegPoliciesBatch person standing
executeTutorial admin outside
"""),
    *_rows_of("admin", """
adminGrafanaQuery admin outside
hideBundle admin their
unhideBundle admin their
composeBroadcast admin row
testWebhookAdmin admin their
updateSupportTicketStatus admin their
adminReviewMessages admin standing
adminCommonsStrikeSubmission admin season
adminAgoraHaltListing admin listing
adminAgoraDelistListing admin listing
"""),
)
TABLE: Tuple[Act, ...] = tuple(replace(a, **DETAILS.get(a.name, {})) for a in _TABLE)

ELSEWHERE: Dict[str, str] = {
    "approveFunding": "mcp_lifecycles: the request read back funded in the agent's own list (a list without it is a "
                      "fault) and the FundingRequestApproved event; earned_ad_compared_held judges what the approval "
                      "route pays, at the ledger, under submitFundingRequest",
    "bulkReinstateAgents": "earned_ad_writes_admin: suspended and reinstated, the agent's status read back",
    "rotateRegistrySigningKey": "earned_ad_pair_last: the published key list gains the key the answer names",
    "rotateOperatorPullToken": "earned_ad_pair_last: the application's pull-token prefix and issue time move",
    "requestFrame": "earned_ad_pair_last: a request of the run's own, read back pending",
    "backfillPullTokens": "earned_ad_pair_last: a token for each approved operator without one, none changed",
    "adminDownloadOperatorBundle": "earned_ad_pair_last: the pair's operator's bundle, its size and checksum",
    "reinstateFederationLicense": "earned_ad_ephemeral: the licence read back active (on an ephemeral target only)",
    "supportReplyTicket": "mcp_lifecycles: the administrator's message read back in the ticket's thread (a thread "
                          "without it, or an empty one, is a fault)",
    "supportCloseTicket": "mcp_lifecycles: the ticket read back resolved or closed (a ticket stating no status is a fault)",
    "createOrganization": "mcp_lifecycles: the OrganizationCreated event, and the organization read in its table: the "
                          "name asked, active, owned by the run's developer (both organization lifecycles)",
    "logEnhancedDispute": "earned_agent_public: the DisputeFiled event, and the dispute read in its table: its "
                          "complainant, its defendant, OPEN",
    "authRegister": "mcp_lifecycles: the developer read in its table by the email it registered: the name asked, one "
                    "row (lifecycle_auth_register_and_logout); earned_agent_public's recovery chain uses the keys its "
                    "answer carries",
    "postChatProgress": "earned_ad_chat_tools: a card in the run's own organization room, read in its table (in that "
                        "room, a card with the title asked, from the run's agent); the same client_ref a second time "
                        "names the same card; a developer outside the room is refused; moved on, its history read, "
                        "refused to a non-author and once closed",
    "authRecoverAccount": "earned_agent_public: on the chain's own developer, the password-set token it answers sets the "
                          "password (then the new one alone signs in), and the same key a second time is refused (400)",
    "submitOnboardRegister": "mcp_lifecycles: refused for any call (the route answers 410 GONE; createAgent replaced it)",
    "submitTegAttestation": "earned_agent_public: the AttestationSubmitted event, and the agent's list names its id "
                            "(a list without it, or an empty one, is a fault)",
}
# rows of this table whose `admin_effect: ` row another module writes: this flow writes none for them (one writer per
# row). 89-MT13: that module reads each one's effect in the target's own table (mcp_lifecycles._read_back): the bundle
# hidden with no report of it left open and shown again, the test delivery of the webhook, the ticket's status
THEIR_ROW: Dict[str, str] = {
    "hideBundle": "mcp_lifecycles", "unhideBundle": "mcp_lifecycles", "updateSupportTicketStatus": "mcp_lifecycles",
    "testWebhookAdmin": "mcp_lifecycles",
}
LINES: Dict[str, str] = {
    **{n: "registry" for n in (
        "adminAgoraGlobalHalt adminCanaryFleetPause adminCanaryFleetResume adminCanaryFleetUpsertRemotePaths "
        "setCanaryMaintenance startSimulation stopSimulation issueFrameBSimulation operatorPortalSelfRestart "
        "cloudOperatorSelfRestart restartCloudOperatorService teardownCloudOperator provisionCloudOperator "
        "selfProvisionOperator resetApiTestSandbox resetApiTestFlowValues eagerBootstrapApiTest runAllApiTests "
        "testApiCategory testApiFlow testApiFederation resyncFrameEventStore svidRefresh runAttestationExpirySweep "
        "runAttestationScheduleCron triggerFederationSync federationDriftScan rotateFederationLicenseSelf").split()},
    **{n: "reads" for n in (
        "adminAgoraOverview adminAgoraParticipants adminAgoraInvariant adminCanaryFleetStatus "
        "adminPromQuery adminQueryEventStore adminReviewGrants guildListOrders guildNetworkBoard supportListTickets "
        "exportTegTransactions operatorPortalSelfLogs simulateFiatPricing verifyPublicAttestationBundle syncChat "
        "triggerSupplyAudit triggerProjectionSnapshot generateTutorialProof").split()},
    **{n: "elsewhere" for n in ELSEWHERE},
    "adminRequest": "proxy",
}
ROWS: Dict[str, Act] = {a.name: a for a in TABLE}
ACTS_TOOLS = tuple(tool_of(a.name) for a in TABLE)


# ── the engine ──────────────────────────────────────────────────────────

Read = Callable[[], Awaitable[Optional[Any]]]


class _NewRow:
    def __repr__(self) -> str:
        return "the one new row"


NEW = _NewRow()   # 89-MT13: what an answer that names nothing names: the one row the call made


@dataclass
class Case:
    """One row's subjects and what its statement must say, as its flow made them."""
    args: Dict[str, Any]
    asker: str                                   # the asker's sign-in
    other: str                                   # the other person's sign-in, on the asker's thing
    wrong: str                                   # a wrong kind of sign-in
    read: Read                                   # the asker's rows of the thing the tool changes (None: unread)
    theirs: Read                                 # the other person's rows, which nothing may change
    named: Callable[[Any], Any] = lambda answer: None   # the id the answer names
    grows: int = 0                               # how many rows the tool says it makes
    want: Mapping[str, Any] = field(default_factory=dict)   # what the named row must hold afterwards
    present: Sequence[str] = ()                  # fields the named row must hold some value in afterwards
    agrees: Sequence[Tuple[str, str]] = ()       # (the answer's key, the row's key) that must say the same
    admin: bool = False                          # the tool is on the administrators' bridge
    parties: Sequence[Mapping[str, Any]] = ()    # for units: the run's own parties, read at the ledger
    moves: Mapping[str, Decimal] = field(default_factory=dict)
    legs: Sequence[um.Leg] = ()
    other_args: Optional[Dict[str, Any]] = None  # the other person's arguments where its sign-in rides in them
    wrong_args: Optional[Dict[str, Any]] = None
    # 89-MT13: rows the tool changes beside the one it names ({id: what it must hold}, or a function of the answer)
    others: Any = field(default_factory=dict)
    other_may: str = ""                          # why the other person may do it too (then it is not asked)
    # an answer whose body says the call was refused (a 200 that carries success false), read as the refusal it is
    body_refuses: Optional[Callable[[dict], bool]] = None
    # 90-MZ: the statuses that say "you may not" to the other person (MAY_NOT, or MAY_NOT_OR_HIDDEN where the route hides what
    # is not theirs), and the door's own words where a gate ahead answers the same status. None: the row is not one of 90-MZ's.
    may_not: Optional[Collection[int]] = None
    says: str = ""


def _changed(before: Any, after: Any) -> bool:
    return json.dumps(before, sort_keys=True, default=str) != json.dumps(after, sort_keys=True, default=str)


def _same(a: Any, b: Any) -> bool:
    """Equal, an amount by its value ('0.5' and '0.500000' are the same amount)."""
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None:
        return a == b
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return a == b


def effect_wrong(case: Case, answer: Any, before: Any, after: Any) -> List[str]:
    """What is wrong with the effect a 2xx answer claims, in our sentences (never a value of the rows)."""
    if not isinstance(before, list) or not isinstance(after, list):
        return ["its statement read no list of rows"]
    wrong = []
    nid = case.named(answer if isinstance(answer, dict) else {})
    if nid is NEW:
        was = {r.get("id") for r in before}
        fresh = [r.get("id") for r in after if r.get("id") not in was]
        if len(fresh) != 1:
            return [f"{len(fresh)} of its rows are new, where it makes one and names nothing"]
        nid = fresh[0]
    others = case.others(answer if isinstance(answer, dict) else {}) if callable(case.others) else case.others
    grew = len(after) == len(before) + case.grows
    if not grew:
        wrong.append(f"the rows grew from {len(before)} to {len(after)}, where it names {case.grows} new")
    now = [r for r in after if r.get("id") == nid]
    if nid is None or len(now) != 1:
        return wrong + [f"what it names is in the rows {len(now)} times, not once"]
    row, was = now[0], [r for r in before if r.get("id") == nid]
    if case.grows and was:
        wrong.append("what it names as new was in the rows before")
    if not case.grows and not was:
        wrong.append("what it names was not in the rows before")
    if not case.grows and was and not _changed(was[0], row):
        wrong.append("the row it names did not change")
    off = [k for k, v in case.want.items() if not _same(row.get(k), v)]
    if off:
        wrong.append(f"the row it names does not hold what was asked in {', '.join(sorted(off))}")
    empty = [k for k in case.present if row.get(k) in (None, "")]
    if empty:
        wrong.append(f"the row it names holds nothing in {', '.join(sorted(empty))}")
    differ = [ak for ak, rk in case.agrees if not _same((answer or {}).get(ak), row.get(rk))]
    if differ:
        wrong.append(f"the answer's {', '.join(sorted(differ))} is not what the rows hold")
    for rid, held in others.items():
        hits = [r for r in after if r.get("id") == rid]
        off = sorted(k for k, v in held.items() if len(hits) != 1 or not _same(hits[0].get(k), v))
        if off:
            wrong.append(f"a row it changes beside the one it names does not hold what it should in {', '.join(off)}")
    skip = {nid, *others}
    if grew and _changed([r for r in before if r.get("id") not in skip], [r for r in after if r.get("id") not in skip]):
        wrong.append("another of the asker's rows changed")
    return wrong


class Env:
    """The run's record and its calls; a test stands in for each method."""

    def __init__(self, rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]):
        from agentvault_registry.api_tests.contracts.earned_ad_writes_own import _Run
        self.rpc, self.parse, self.bag, self.outcomes = rpc, parse, bag, outcomes
        self.run = _Run(rpc, parse, bag, outcomes)
        self.own = Throwaways(rpc, parse, bag, "acts")
        self.run.own = self.own

    async def bond(self, party: dict) -> Optional[str]:
        """A treasury-backed bond for an agent of the run's own (it moves no units): an agent that is paid needs one
        (the reputation bond is the door to offering services). None, or why it could not be given."""
        from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop
        return await _backstop(self.bag, self.parse, party["did"], party.get("owner_jwt"))

    # the record
    def fault(self, tool: str, sentence: str) -> None:
        self.run.fault(tool, sentence)

    def skip(self, tools: Sequence[str], why: str) -> None:
        self.run.skip(tools, why)

    def passed(self, tool: str, held: str) -> None:
        """The healthy row of a row held without a 2xx of its own (a refusal for every caller)."""
        name = effect_name(tool)
        row = lc()._make_outcome(tool, "admin", True, "200", 0, None, {}, expect_status="success")
        row.update(tool_name=name, contract_tier="admin_effect", result_excerpt={"held": held})
        self.outcomes[name] = row

    # the calls
    def on(self, admin: bool, jwt: str) -> Any:
        """A record of this run that calls as `jwt`, on the administrators' bridge where the tool is only there."""
        from agentvault_registry.api_tests.contracts.earned_ad_writes_own import _Run
        other = _Run(self.bag.rpc_admin if admin else self.rpc, self.parse, self.bag, self.outcomes)
        other.jwt, other.own, other.tag = jwt, self.own, self.run.tag
        return other

    async def act(self, caller: Any, tool: str, args: Dict[str, Any]) -> Tuple[bool, Any]:
        from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
        return await _private(caller, tool, args)

    async def rows(self, tool: str, sql: str, **params: Any) -> Optional[Any]:
        read, value = await self.run.db(tool_of(tool), sql, **params)
        if not read:
            return None
        return json.loads(value) if isinstance(value, str) else (value if value is not None else [])

    # the books (batch 6)
    async def resting(self, tool: str, parties: Sequence[Mapping[str, Any]]) -> Optional[um.Snapshot]:
        from agentvault_registry.api_tests.contracts.earned_ad_compared_money import resting
        return await resting(self.run, tool, parties)

    async def judged(self, tool: str, parties: Sequence[Mapping[str, Any]], before: um.Snapshot,
                     moves: Mapping[str, Decimal], legs: Sequence[um.Leg]) -> bool:
        from agentvault_registry.api_tests.contracts.earned_ad_compared_money import judged
        return await judged(self.run, tool, parties, before, moves=moves, legs=legs)

    async def nothing_moved(self, tool: str, parties: Sequence[Mapping[str, Any]], before: um.Snapshot, what: str) -> bool:
        from agentvault_registry.api_tests.contracts.earned_ad_compared_money import nothing_moved
        return await nothing_moved(self.run, tool, parties, before, what)

    async def snapshot(self, parties: Sequence[Mapping[str, Any]]) -> um.Snapshot:
        from agentvault_registry.api_tests.contracts.earned_ad_compared_money import snapshot
        return await snapshot(self.run, parties)


def _refused(env: Env, tool: str, verdict: str, code: Any, done_is: str, what: str,
             who: Optional[Collection[int]] = None, answer: Any = None, words: str = "") -> bool:
    """True when it was refused. Done is the fault; anything else leaves the row not measured. 90-MZ: with `who`, a refusal
    with another status, or without the door's `words`, is red (earned_ad_writes_own.not_for_who), and one that names no status
    is not measured."""
    if verdict == DONE:
        env.fault(tool, done_is)
    elif verdict != REFUSED:
        env.skip((tool,), f"{what} was not measured: no refusal and no plain answer came back (HTTP {code or 'none'})")
    elif who is not None:
        status = int(code) if str(code or "").isdigit() else None
        if status is None:
            env.skip((tool,), f"{what} was not measured: the refusal named no status")
            return False
        why = not_for_who(status, said(answer) if answer else "", who, words)
        if why:
            env.fault(tool, why)
            return False
    return verdict == REFUSED


async def _still(env: Env, tool: str, case: Case, before: Any, theirs: Any, book: Optional[um.Snapshot], what: str) -> bool:
    """After a call that had to change nothing: the asker's rows, the other person's and the books are as they were."""
    after, now = await case.read(), await case.theirs()
    if after is None or now is None:
        env.skip((tool,), f"after {what} the rows could not be read")
        return False
    wrong = [w for w, bad in (("the asker's rows changed", _changed(before, after)),
                              ("the other person's rows changed", _changed(theirs, now))) if bad]
    if wrong:
        env.fault(tool, f"after {what}: {'; '.join(wrong)}")
        return False
    if case.parties and book is not None:
        return await env.nothing_moved(tool, case.parties, book, what)
    return True


async def hold(env: Env, row: Act, case: Case) -> None:
    tool = tool_of(row.name)
    asker = env.on(case.admin, case.asker)
    before, theirs = await case.read(), await case.theirs()
    if before is None or theirs is None:
        return env.skip((tool,), "not judged: the rows could not be read before the call")
    book = await env.resting(tool, case.parties) if case.parties else None
    if case.parties and book is None:
        return
    nid = None
    if row.refused:
        verdict, _answer, code = await asker.asked(row.name, case.args)
        if not _refused(env, tool, verdict, code, "it was done, where it is refused for every caller",
                        "whether it is refused"):
            return
        if not await _still(env, tool, case, before, theirs, book, "the refusal"):
            return
    else:
        ok, answer = await env.act(asker, tool, case.args)
        if not ok:
            return
        after = await case.read()
        now = await case.theirs()
        if after is None or now is None:
            return env.skip((tool,), "not judged: the rows could not be read after the call")
        wrong = effect_wrong(case, answer, before, after)
        if _changed(theirs, now):
            wrong.append("the other person's rows changed")
        if wrong:
            return env.fault(tool, f"it answered 2xx and {'; '.join(wrong)}")
        if case.parties:
            if not await env.judged(tool, case.parties, book, case.moves, case.legs):
                return
            book = await env.snapshot(case.parties)
        before, nid = after, case.named(answer if isinstance(answer, dict) else {})
    # the same call a second time
    verdict, answer, code = await asker.asked(row.name, case.args)
    if row.again == "refused" or row.refused:
        if not _refused(env, tool, verdict, code, "a second identical call was taken", "whether a second call is refused"):
            return
    elif verdict == REFUSED:
        return env.fault(tool, f"a second identical call, which it promises to answer, was refused (HTTP {code})")
    elif verdict != DONE:
        return env.skip((tool,), f"the second call was not measured: no plain answer came back (HTTP {code or 'none'})")
    elif row.again == "new":
        after, now = await case.read(), await case.theirs()
        if after is None or now is None:
            return env.skip((tool,), "after the second call the rows could not be read")
        wrong = effect_wrong(case, answer, before, after)
        if nid is not NEW and case.named(answer if isinstance(answer, dict) else {}) == nid:
            wrong.append("it named the first thing again")
        if _changed(theirs, now):
            wrong.append("the other person's rows changed")
        if wrong:
            return env.fault(tool, f"a second identical call, which makes a second thing: {'; '.join(wrong)}")
        before = after
    elif case.named(answer if isinstance(answer, dict) else {}) != nid:
        return env.fault(tool, "a second identical call named another thing than the first")
    if row.again != "new" and not await _still(env, tool, case, before, theirs, book, "the second call"):
        return
    # the other person, on the asker's thing; then a wrong kind of sign-in
    for i, (jwt, args, done_is, what) in enumerate((
            (case.other, case.other_args or case.args, "the other person acted on the asker's thing", "the other person's call"),
            (case.wrong, case.wrong_args or case.args, "a wrong kind of sign-in was taken", "a wrong sign-in"))):
        if i == 0 and case.other_may:
            continue
        verdict, answered, code = await env.on(case.admin, jwt).asked(row.name, args)
        if verdict == DONE and case.body_refuses is not None and case.body_refuses(
                answered if isinstance(answered, dict) else {}):
            verdict = REFUSED
        who = case.may_not if i == 0 else None          # 90-MZ: the other person; a wrong kind of sign-in keeps the rule
        if not _refused(env, tool, verdict, code, done_is, f"whether {what} is refused", who, answered,
                        case.says if i == 0 else ""):
            return
        if not await _still(env, tool, case, before, theirs, book, what):
            return
    if row.refused:
        env.passed(tool, "refused for every caller; the rows read and both accounts at the ledger as before")


# ── the flows ───────────────────────────────────────────────────────────

STATEMENTS = {
    "ratings": ("SELECT (coalesce((SELECT jsonb_agg(jsonb_build_object('id', rater_dev_id::text, 'rating', rating, "
                "'comment', comment) ORDER BY rater_dev_id) FROM bundle_ratings WHERE bundle_id = CAST(:bid AS UUID)), "
                "'[]'::jsonb) || coalesce((SELECT jsonb_agg(jsonb_build_object('id', 'counters', 'sum', rating_sum, "
                "'count', rating_count)) FROM agent_bundles WHERE id = CAST(:bid AS UUID)), '[]'::jsonb))::text"),
    "ratings_by": ("SELECT coalesce(jsonb_agg(jsonb_build_object('id', bundle_id::text, 'rating', rating, 'comment', "
                   "comment) ORDER BY bundle_id), '[]'::jsonb)::text FROM bundle_ratings WHERE rater_dev_id = :dev"),
    "reports": ("SELECT coalesce(jsonb_agg(jsonb_build_object('id', id::text, 'reporter', reporter_dev_id::text, "
                "'reason', reason_code, 'comment', comment) ORDER BY id), '[]'::jsonb)::text FROM bundle_reports "
                "WHERE bundle_id = CAST(:bid AS UUID)"),
    "reports_by": ("SELECT coalesce(jsonb_agg(jsonb_build_object('id', id::text, 'bundle', bundle_id::text, 'reason', "
                   "reason_code) ORDER BY id), '[]'::jsonb)::text FROM bundle_reports WHERE reporter_dev_id = :dev"),
    "versions": ("SELECT coalesce(json_agg(json_build_object('id', id, 'version', version, 'changelog', changelog, "
                 "'is_current', is_current, 'is_stable', is_stable) ORDER BY id), '[]'::json)::text "
                 "FROM agent_versions WHERE agent_did = :did"),
    "pipelines": ("SELECT coalesce(json_agg(json_build_object('id', id::text, 'name', pipeline_name, 'trigger', trigger_type, "
                  "'active', is_active) ORDER BY id), '[]'::json)::text FROM agent_pipelines WHERE agent_did = :did"),
    "bundles": ("SELECT coalesce(json_agg(json_build_object('id', id::text, 'name', name, 'kind', bundle_kind, 'visibility', "
                "visibility, 'sha256', bundle_sha256) ORDER BY id), '[]'::json)::text FROM agent_bundles "
                "WHERE source_dev_id = :dev"),
    "agents": ("SELECT coalesce(json_agg(json_build_object('id', a.did, 'name', c.name, 'status', a.status::text) "
               "ORDER BY a.did), '[]'::json)::text FROM agents a LEFT JOIN agent_cards c ON c.agent_did = a.did "
               "WHERE a.creator_developer_id = :dev AND a.status::text <> 'revoked'"),
    "forks": ("SELECT coalesce(json_agg(json_build_object('id', id::text, 'name', name, 'kind', bundle_kind, 'from', "
              "forked_from_bundle_id::text) ORDER BY id), '[]'::json)::text FROM agent_bundles "
              "WHERE source_dev_id = :dev AND forked_from_bundle_id IS NOT NULL"),
    "notices": ("SELECT coalesce(json_agg(json_build_object('id', id::text, 'title', title, 'active', is_active, 'email', "
                "send_email) ORDER BY id), '[]'::json)::text FROM admin_broadcasts WHERE target_developer_id = :dev"),
    "authorizations": ("SELECT coalesce(json_agg(json_build_object('id', id, 'status', status::text, 'consumed', "
                       "consumed_at IS NOT NULL, 'target', target_agent_did) ORDER BY id), '[]'::json)::text "
                       "FROM a2a_payment_authorizations WHERE caller_did = :did"),
    "subject": ("SELECT json_build_object('agent', (SELECT status FROM agents WHERE did = :did), 'settlements', "
                "(SELECT coalesce(json_agg(json_build_object('id', id, 'status', status) ORDER BY id), '[]'::json) "
                "FROM cross_registry_settlements WHERE defendant_did = :did OR complainant_did = :did))::text"),
}


def _reader(env: Env, row: Act, statement: str = "", **params: Any) -> Read:
    return lambda: env.rows(row.name, STATEMENTS[statement or row.reads], **params)


@dataclass(frozen=True)
class Make:
    """A tool that makes one thing of the asker's: its arguments (agent A, a mark of the run's), the answer's key that
    names the thing, what the thing's row must hold, the other person's arguments, and the call that takes it away."""
    args: Callable[[dict, str], Dict[str, Any]]
    named: Any                                   # the answer's key, or a function of the answer (89-MT13)
    want: Callable[[str], Dict[str, Any]]
    other: Callable[[dict, str], Dict[str, Any]]
    undo: Tuple[str, Callable[[dict, str], Dict[str, Any]]]
    by: str = "did"                              # the statement reads by the agent's did, or "dev" by its developer
    agrees: Tuple[Tuple[str, str], ...] = ()
    may: str = ""                                # why the other person may make one too (89-MT13: then not asked)
    may_not: Optional[Collection[int]] = None    # 90-MZ: Case.may_not and Case.says for the other person's call
    says: str = ""


CICD_DOOR = "require ownership"   # services/agent_cicd_service._get_agent_with_permission: versions and pipelines alike
# 90-MZ: a bundle the caller may not see or bundle answers like one that is not there, 404 from V0690 (plan 5b number 18;
# createBundle answered 400, forkBundle 200 with success false, until then)
BUNDLE_NOT_OWNED = "not found or not owned by you"
BUNDLE_HIDDEN = "Bundle not found"


def _upload(mark: str) -> str:
    """89-MT13: one agent's export in the legacy JSON form the upload route still takes, named by the run."""
    return base64.b64encode(json.dumps({"agent": {"name": mark, "description": mark}}).encode()).decode()


def _first_did(answer: Any) -> Optional[str]:
    made = answer.get("produced_agents") if isinstance(answer, dict) else None
    first = made[0] if isinstance(made, list) and made and isinstance(made[0], dict) else {}
    return _id(first.get("did"))


_STAGES = {"stages": [{"name": "noop"}]}
MAKES: Dict[str, Make] = {
    "createVersion": Make(
        args=lambda a, m: {"agent_did": a["did"], "version": m, "release_notes": m}, named="version_id",
        want=lambda m: {"version": m, "changelog": m, "is_current": False},
        other=lambda a, m: {"agent_did": a["did"], "version": f"{m}b", "release_notes": m},
        undo=("deleteVersion", lambda a, rid: {"agent_did": a["did"], "version_id": rid}), may_not=MAY_NOT, says=CICD_DOOR),
    "createPipeline": Make(
        args=lambda a, m: {"agent_did": a["did"], "pipeline_name": m, "pipeline_config": _STAGES}, named="pipeline_id",
        want=lambda m: {"name": m, "trigger": "manual"},
        other=lambda a, m: {"agent_did": a["did"], "pipeline_name": f"{m}b", "pipeline_config": _STAGES},
        undo=("deletePipeline", lambda a, rid: {"agent_did": a["did"], "pipeline_id": rid}), may_not=MAY_NOT, says=CICD_DOOR),
    "createBundle": Make(
        args=lambda a, m: {"bundle_data": {"agent_dids": [a["did"]], "kind": "snapshot", "name": m,
                                           "visibility": "private", "sign": False}}, named="id",
        want=lambda m: {"name": m, "kind": "snapshot", "visibility": "private"},
        other=lambda a, m: {"bundle_data": {"agent_dids": [a["did"]], "kind": "snapshot", "name": f"{m}b",
                                            "visibility": "private", "sign": False}},
        undo=("deleteBundle", lambda a, rid: {"bundle_id": rid}), by="dev",
        agrees=(("name", "name"), ("kind", "kind"), ("sha256", "sha256")), may_not=MAY_NOT_OR_HIDDEN, says=BUNDLE_NOT_OWNED),
    # 89-MT13
    "createAgent": Make(
        args=lambda a, m: {"name": m, "description": m}, named="did", want=lambda m: {"name": m},
        other=lambda a, m: {"name": f"{m}b", "description": m},
        undo=("deleteMyAgentByDev", lambda a, rid: {"agent_did": rid}), by="dev",
        may="any verified developer makes agents of their own: the other person's call makes theirs, not the asker's"),
    "restoreFromUpload": Make(
        args=lambda a, m: {"bundle_b64": _upload(m), "filename": f"{m}.json"}, named=_first_did,
        want=lambda m: {"name": m}, other=lambda a, m: {"bundle_b64": _upload(f"{m}b"), "filename": f"{m}b.json"},
        undo=("deleteMyAgentByDev", lambda a, rid: {"agent_did": rid}), by="dev",
        may="an upload restores into agents of whoever sends it: the other person's call makes theirs"),
}


def _mark(env: Env, row: Act) -> str:
    """A name of the run's own, at most 20 characters (a version's column holds 20)."""
    return f"mt11{row.name[6:9].lower()}-{env.run.tag}"


async def _undo_all(env: Env, row: Act, a: dict, read: Read, make: Make, mark: str, known: Any = None) -> None:
    """Takes away every thing of this row's mark that the rows hold, and (89-MT13) every row that was not there before
    the flow (`known`): a thing the registry made without the name asked is the run's too. What cannot be taken away
    stays named nowhere else."""
    rows = await read()
    tool, args = make.undo
    was = {k.get("id") for k in known} if isinstance(known, list) else None
    for r in rows if isinstance(rows, list) else ():
        if str(r.get("name", r.get("version"))).startswith(mark) or (was is not None and r.get("id") not in was):
            await env.on(False, a["owner_jwt"]).call(tool, args(a, str(r.get("id"))))


def _made(make: Make):
    async def flow(env: Env, row: Act, a: dict, b: dict) -> None:
        mark, key = _mark(env, row), ("dev", "developer_id") if make.by == "dev" else ("did", "did")
        read = _reader(env, row, **{key[0]: a[key[1]]})
        known = await read()
        try:
            await hold(env, row, Case(
                args=make.args(a, mark), asker=a["owner_jwt"], other=b["owner_jwt"], wrong=a["agent_jwt"], read=read,
                theirs=_reader(env, row, **{key[0]: b[key[1]]}),
                named=make.named if callable(make.named) else (lambda ans: _id(ans.get(make.named))), grows=1,
                want=make.want(mark), agrees=make.agrees, other_args=make.other(a, mark),
                wrong_args=make.other(a, f"{mark}w"), other_may=make.may, may_not=make.may_not, says=make.says))
        finally:
            await _undo_all(env, row, a, read, make, mark, known)
    return flow


def _id(value: Any) -> Optional[str]:
    return None if value is None else str(value)


async def _activate(env: Env, row: Act, a: dict, b: dict) -> None:
    mark = _mark(env, row)
    ok, made = await env.on(False, a["owner_jwt"]).call("createVersion", {"agent_did": a["did"], "version": mark,
                                                                         "release_notes": mark})
    vid = _id(made.get("version_id")) if ok else None
    if not vid:
        return env.skip((tool_of(row.name),), "maker: no version of the run's own could be made")
    await hold(env, row, Case(
        args={"agent_did": a["did"], "version_id": vid}, asker=a["owner_jwt"], other=b["owner_jwt"], wrong=a["agent_jwt"],
        read=_reader(env, row, did=a["did"]), theirs=_reader(env, row, did=b["did"]), named=lambda ans: vid,
        want={"is_current": True}, may_not=MAY_NOT, says=CICD_DOOR))


async def _own_bundle(env: Env, a: dict, mark: str) -> Optional[str]:
    """A private bundle of A's developer, of agent A, for the rows that act on a bundle (deleted by the flow)."""
    ok, made = await env.on(False, a["owner_jwt"]).call("createBundle", MAKES["createBundle"].args(a, mark))
    return _id(made.get("id")) if ok and isinstance(made, dict) else None


def _on_bundle(case_of: Callable[[Env, Act, dict, dict, str, str], Case]):
    async def flow(env: Env, row: Act, a: dict, b: dict) -> None:
        mark = _mark(env, row)
        bid = await _own_bundle(env, a, mark)
        if not bid:
            return env.skip((tool_of(row.name),), "maker: no bundle of the run's own could be made")
        try:
            await hold(env, row, case_of(env, row, a, b, bid, mark))
        finally:
            await env.on(False, a["owner_jwt"]).call("deleteBundle", {"bundle_id": bid})
    return flow


def _rating(env: Env, row: Act, a: dict, b: dict, bid: str, mark: str) -> Case:
    return Case(args={"bundle_id": bid, "rating": 4, "comment": mark}, asker=a["owner_jwt"], other=b["owner_jwt"],
                wrong=a["agent_jwt"], read=_reader(env, row, bid=bid),
                theirs=_reader(env, row, "ratings_by", dev=b["developer_id"]), named=lambda ans: str(a["developer_id"]),
                grows=1, want={"rating": 4, "comment": mark}, others={"counters": {"sum": 4, "count": 1}})


def _report(env: Env, row: Act, a: dict, b: dict, bid: str, mark: str) -> Case:
    return Case(args={"bundle_id": bid, "reason": "other", "details": mark}, asker=a["owner_jwt"], other=b["owner_jwt"],
                wrong=a["agent_jwt"], read=_reader(env, row, bid=bid),
                theirs=_reader(env, row, "reports_by", dev=b["developer_id"]), named=lambda ans: NEW, grows=1,
                want={"reporter": str(a["developer_id"]), "reason": "other", "comment": mark},
                other_may="any signed-in developer may report a bundle whose id they know (the route's rule)")


async def _rollback(env: Env, row: Act, a: dict, b: dict) -> None:
    mark, dev, made = _mark(env, row), env.on(False, a["owner_jwt"]), []
    for s in ("a", "b"):
        ok, answer = await dev.call("createVersion", {"agent_did": a["did"], "version": mark + s, "release_notes": mark})
        vid = _id(answer.get("version_id")) if ok and isinstance(answer, dict) else None
        if not vid:
            return env.skip((tool_of(row.name),), "maker: no version of the run's own could be made")
        made.append(vid)
    ok, _ = await dev.call("activateVersion", {"agent_did": a["did"], "version_id": made[1]})
    if not ok:
        return env.skip((tool_of(row.name),), "maker: the second version could not be made current")
    await hold(env, row, Case(
        args={"agent_did": a["did"], "version_id": made[0]}, asker=a["owner_jwt"], other=b["owner_jwt"],
        wrong=a["agent_jwt"], read=_reader(env, row, did=a["did"]), theirs=_reader(env, row, did=b["did"]),
        named=lambda ans: made[0], want={"is_current": True}, others={made[1]: {"is_current": False}},
        may_not=MAY_NOT, says=CICD_DOOR))


async def _fork(env: Env, row: Act, a: dict, b: dict) -> None:
    """89-MT13: A's developer forks its own private bundle; each fork's child bundle and the agents it restored are
    taken away after, and the bundle too."""
    mark = _mark(env, row)
    bid = await _own_bundle(env, a, mark)
    if not bid:
        return env.skip((tool_of(row.name),), "maker: no bundle of the run's own could be made")
    made: Dict[str, dict] = {}
    # the other person's agents before: a fork it should not have been given restores agents of its own
    theirs_before = await env.rows(row.name, STATEMENTS["agents"], dev=b["developer_id"])

    def named(answer: Any) -> Optional[str]:
        child = _id(answer.get("forked_bundle_id")) if isinstance(answer, dict) else None
        if child:
            made[child] = answer
        return child
    try:
        await hold(env, row, Case(
            args={"bundle_id": bid, "new_name": f"{mark}f"}, asker=a["owner_jwt"], other=b["owner_jwt"],
            wrong=a["agent_jwt"], read=_reader(env, row, dev=a["developer_id"]),
            theirs=_reader(env, row, dev=b["developer_id"]), named=named, grows=1,
            want={"name": f"{mark}f", "kind": "snapshot", "from": bid},
            body_refuses=lambda answer: answer.get("success") is False, may_not=MAY_NOT_OR_HIDDEN, says=BUNDLE_HIDDEN))
    finally:
        own = env.on(False, a["owner_jwt"])
        for child, answer in made.items():
            for agent in answer.get("produced_agents") or []:
                if isinstance(agent, dict) and agent.get("did"):
                    await own.call("deleteMyAgentByDev", {"agent_did": str(agent["did"])})
            await own.call("deleteBundle", {"bundle_id": child})
        await own.call("deleteBundle", {"bundle_id": bid})
        # what the other person was wrongly given (a fault already filed) is taken away too
        known = {r.get("id") for r in theirs_before} if isinstance(theirs_before, list) else None
        them = env.on(False, b["owner_jwt"])
        for r in await env.rows(row.name, STATEMENTS["forks"], dev=b["developer_id"]) or ():
            if r.get("from") == bid:
                await them.call("deleteBundle", {"bundle_id": str(r.get("id"))})
        for r in (await env.rows(row.name, STATEMENTS["agents"], dev=b["developer_id"]) or ()) if known is not None else ():
            if r.get("id") not in known:
                await them.call("deleteMyAgentByDev", {"agent_did": str(r.get("id"))})


async def _notice(env: Env, row: Act, a: dict, b: dict) -> None:
    """89-MT13: a direct notice to A's developer alone (a broadcast without its target reaches every developer, so none
    is sent without one), retracted after."""
    mark, dev, them = _mark(env, row), str(a.get("developer_id") or ""), str(b.get("developer_id") or "")
    if not (dev.isdigit() and them.isdigit()):
        return env.skip((tool_of(row.name),), "maker: the run's developers have no id to address a notice to, and a "
                                              "broadcast without one reaches every developer")
    read = _reader(env, row, dev=int(dev))
    try:
        await hold(env, row, Case(
            args={"title": mark, "body": f"MCP tester notice {mark}, to the run's own developer, retracted in its run",
                  "broadcast_type": "info", "target_developer_id": int(dev)},
            asker=env.bag.developer_jwt, other=b["owner_jwt"], wrong=a["agent_jwt"], read=read,
            theirs=_reader(env, row, dev=int(them)), named=lambda answer: _id(answer.get("id")), grows=1,
            want={"title": mark, "active": True, "email": False}, admin=True,
            may_not=MAY_NOT))                # one reason only: the administrators' server signs in no one else
    finally:
        rows = await read()
        for r in rows if isinstance(rows, list) else ():
            if str(r.get("title")).startswith(mark) and r.get("active"):
                await env.on(True, env.bag.developer_jwt).call("retractBroadcast", {"broadcast_id": int(r["id"])})


async def _verify(env: Env, row: Act, a: dict, b: dict) -> None:
    """89-MT13: A authorizes a payment to B (a check of A's balance: nothing is held or moved); B verifies its token.
    B is given a bond first: a payment to an agent without one is refused (seen on sbx-alpha, 2026-12-26)."""
    tool = tool_of(row.name)
    why = await env.bond(b)
    if why:
        return env.skip((tool,), f"maker: the payee could not be given its bond ({why})")
    ok, made = await env.on(False, a["agent_jwt"]).call("authorizePayment", {
        "agent_jwt": a["agent_jwt"], "target_agent_did": b["did"], "amount": "0.01", "ttl_seconds": 300,
        "idempotency_key": f"mcp-mt13-verify-{env.run.tag}"})
    token = made.get("token") if ok and isinstance(made, dict) else None
    if not token or not made.get("token_id"):
        return env.skip((tool,), f"maker: no payment of the run's own could be authorized ({said(made)})")
    await hold(env, row, Case(
        args={"token": token, "agent_jwt": b["agent_jwt"]}, asker=b["agent_jwt"], other=a["agent_jwt"],
        wrong=b["owner_jwt"], read=_reader(env, row, did=a["did"]), theirs=_reader(env, row, did=b["did"]),
        named=lambda answer: _id(answer.get("token_id")),
        want={"status": "consumed", "consumed": True, "target": b["did"]},
        other_may="the token is its bearer's proof: any agent that holds it may verify it (the route's rule)",
        wrong_args={"token": token}))


def _refusal(args: Callable[[dict, dict, str], Dict[str, Any]]):
    """A flow for a tool refused for every caller, signed in as its row's `who`: the asker, the same call again, the
    other person, a wrong kind of sign-in."""
    async def flow(env: Env, row: Act, a: dict, b: dict) -> None:
        agent = row.who == "agent"
        if row.who == "admin":
            asker, other, wrong = env.bag.developer_jwt, b["owner_jwt"], a["agent_jwt"]
        elif agent:
            asker, other, wrong = a["owner_jwt"], b["owner_jwt"], a["owner_jwt"]
        else:
            asker, other, wrong = a["owner_jwt"], b["owner_jwt"], a["agent_jwt"]
        mine = args(a, b, env.run.tag)
        await hold(env, row, Case(
            args=mine, asker=asker, other=other, wrong=wrong, admin=row.who == "admin", parties=[a, b],
            read=_reader(env, row, did=a["did"]), theirs=_reader(env, row, did=b["did"]),
            other_args={**mine, "agent_jwt": b["agent_jwt"]} if agent else None,
            wrong_args={**mine, "agent_jwt": a["owner_jwt"]} if agent else None))
    return flow


_WHY_ROW = "the MCP tester (batch 10)"
_NOWHERE = "https://mcp-tester.invalid"
# the arguments of each row refused for every caller: (agent A, agent B, the run's tag) -> the call's arguments
REFUSALS: Dict[str, Callable[[dict, dict, str], Dict[str, Any]]] = {
    "claimTegPayouts": lambda a, b, t: {"agent_did": a["did"]},
    "claimLockPayouts": lambda a, b, t: {"agent_jwt": a["agent_jwt"]},
    "resolveTegDispute": lambda a, b, t: {"agent_jwt": a["agent_jwt"], "dispute_id": f"mcp-tester-{t}",
                                          "resolution": "RESOLVED_NO_ACTION"},
    "blockFederationAgent": lambda a, b, t: {"agent_did": a["did"], "reason": _WHY_ROW},
    "unblockFederationAgent": lambda a, b, t: {"agent_did": a["did"], "reason": _WHY_ROW},
    "federationCliAudit": lambda a, b, t: {"action": f"mcp-tester-{t}", "cli_version": "0.0.0", "actor_host": "mcp-tester",
                                           "actor_user": "mcp-tester", "dry_run": True, "exit_code": 0},
    "ironhandRegisterAgentProxy": lambda a, b, t: {"agent_did": a["did"], "spire_data": {}},
    "ironhandDeleteAgentProxy": lambda a, b, t: {"agent_did": a["did"]},
    # dispute_id 1, not 0: the tool refuses a falsy field itself ("all 8 fields required") and the route was never asked (live, 20:18Z)
    "federationSlashRequest": lambda a, b, t: {
        "settlement_id": f"mcp-tester-{t}", "dispute_id": 1, "ruling": "IN_FAVOR_OF_COMPLAINANT", "amount": 1,
        "complainant_did": b["did"], "defendant_did": a["did"], "origin_registry_url": _NOWHERE,
        "callback_url": f"{_NOWHERE}/callback"},
    "federationSyncRequest": lambda a, b, t: {"agent_jwt": a["agent_jwt"], "request_data": {}},
}
FLOWS: Dict[str, Callable[..., Awaitable[None]]] = {
    **{name: _made(make) for name, make in MAKES.items()},
    "activateVersion": _activate,
    "rollbackVersion": _rollback,
    "rateBundle": _on_bundle(_rating),
    "reportBundle": _on_bundle(_report),
    "forkBundle": _fork,
    "composeBroadcast": _notice,
    "verifyPayment": _verify,
    **{name: _refusal(args) for name, args in REFUSALS.items()},
}


async def lifecycle_compared_acts(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _party
    from agentvault_registry.api_tests.contracts.earned_agent_public import sandbox_stated
    env = Env(rpc, parse, bag, outcomes)
    for a in TABLE:
        if a.word and a.name not in THEIR_ROW:
            env.skip((tool_of(a.name),), f"{a.word}: {WHY[a.word]}")
    built = [a for a in TABLE if not a.word]
    if getattr(bag, "target_db", None) is None:
        return env.skip([tool_of(a.name) for a in built], "source: the runner injected no way to read the target's rows")
    if getattr(bag, "rpc_admin", None) is None:
        return env.skip([tool_of(a.name) for a in built], "source: the runner injected no administrators' bridge")
    took, body, code = await rpc(tool_of("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return env.skip([tool_of(a.name) for a in built], f"subjects of the run's own are made only where the target "
                                                          f"itself states 'sandbox': {why}")
    try:
        a, b = await _party(env.own, "acts-a"), await _party(env.own, "acts-b")
        if a.get("why") or b.get("why"):
            return env.skip([tool_of(x.name) for x in built], f"subjects: the two could not be made: "
                                                              f"{a.get('why') or b.get('why')}")
        # The run's own reads go out signed in (A's owner): the MCP route refuses a call that carries no Bearer header,
        # also when its agent_jwt names the agent, so a snapshot's getMyBalance read no held units without it.
        env.run.jwt = a["owner_jwt"]
        for row in built:
            try:
                await FLOWS[row.name](env, row, a, b)
            except Exception as e:  # noqa: BLE001  one row's failure is that row's: the others are still measured
                env.skip((tool_of(row.name),), f"error: the check itself failed ({type(e).__name__})")
    finally:
        await env.own.close()


LIFECYCLES: List[Dict[str, Any]] = [{"name": "earn_compared_acts", "makes": True, "runner": lifecycle_compared_acts,
                                     "needs": ("target_db",)}]
