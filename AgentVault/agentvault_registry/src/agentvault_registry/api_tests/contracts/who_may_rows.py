"""V0690 90-MZ: of every MCP tool that writes, who may, and whether a row of the tester asks as somebody who may not.

The list of the writers is the effect survey's (tests/mcp_effect_row_survey.py, 90-MW). For each writer this file says one of:

- RIGHT: who the right one is (the owner of the thing, an organization's administrator, a party of the contract, the poster,
  an administrator of the registry, ...). Somebody else can name the thing, so somebody without the right can ask.
- NOT_JUDGED: why nobody can ask without the right: the act is the caller's own (its token says whose units or account, and no
  argument names somebody else's thing), or the route is open and the secret it carries is the right (a wrong secret is a
  refusal for another reason), or no live run may stage it: its reason says why, and the named offline test holds the
  refusal (91-MT group 2). An agent's permission (require_agent_permission, the RBAC switches) is the right of the eight
  tools whose only gate beyond "own" is one (91-MT group 5): they stand in RIGHT, and their rows ask the same agent without
  the permission.
- Every tool of the administrators' server: an administrator of the registry (ADMIN_RIGHT), one rule for all of them, but
  its sign-in step, which stands in NOT_JUDGED.

ADMIN_HELD names the offline test that holds every tool of the administrators' server: through the server's own handler,
everybody who is no administrator is refused before the tool runs, and an administrator gets through (the control). Live, one
tool per group. OFFLINE names public tools held the same way at their route (OFFLINE_HELD), with the app's own dependencies:
the route each one asks, which the count's test holds to the effect survey's request.

ROWS names, for a tool of RIGHT or of the administrators' server, the row in which somebody without the right asks, is refused
for that reason (401, 403, or 404 where the route hides what is not yours) and the thing reads as before through another door.
A refusal for another reason (an id that names nothing, a wrong amount, a second use) is no such row. A row without the read
afterwards is no such row either.

tests/test_mcp_who_may_90mz.py holds this file to the survey both ways and the writers without such a row to
tests/mcp_who_may_census.json, a list that can only get shorter.

WEAKER (91-MT group 6) asks another question of the same writers: the same person with a weaker credential, where the act is
done signed in only. It names, for every MCP tool that reaches such a door by name, the row in which that person asks with the
weaker credential (refused with the door's words, the thing read as before), or why no such row can be and what holds the door.
"""
from __future__ import annotations

from typing import Dict

ADMIN_RIGHT = "an administrator of the registry: every tool of the administrators' server"
ADMIN_HELD = "test_mcp_admin_tools_refuse_others_90mz.py"     # 90-MZ point 2, in tests/

# public tools held offline at their route by tests/OFFLINE_HELD: nobody, a signed-in person without the right, an agent and
# the other kind of caller are refused before the handler runs, and the right one reaches it (the control)
OFFLINE_HELD = "test_mcp_route_gates_refuse_others_90mz.py"
_SETTLEMENT = "/api/v1/federation/disputes/settlements/{settlement_id}"
OFFLINE: Dict[str, str] = {
    "approveDisputeSettlement": f"POST {_SETTLEMENT}/approve",
    "closeDisputeSettlement": f"POST {_SETTLEMENT}/close",
    "rejectDisputeSettlement": f"POST {_SETTLEMENT}/reject",
    "updatePeerSlashConfig": "PUT /api/v1/federation/disputes/peer-slash-config/{peer_id}",
    "createTegPoliciesBatch": "POST /api/v1/teg/policies/batch",
    "updateTegPolicy": "PUT /api/v1/teg/policies/{policy_id}",
    "federationProposeRaise": "POST /api/v1/governance/federation/propose",
    "federationVetoProposal": "POST /api/v1/governance/federation/proposals/{proposal_id}/veto",
    "operatorPortalSelfRestart": "POST /api/v1/operator-portal/self-restart",
    "triggerFederationSync": "POST /api/v1/federation/sync/trigger",
}

_AGENT_OWNER = "the person who owns the named agent"
# 90-MZ: services/agent_cicd_service._get_agent_with_permission, every CI/CD write and the relay (_owned_relay_url)
_CICD = "the named agent's creator, or a member of its organization (role member or above)"
_ORG_ADMIN = "an administrator of the named organization"
_REG_ADMIN = "a person with the registry's administrator flag (require_admin_flag)"
_PEER = "a peer registry, by its federation identity"
_CLIENT, _PROVIDER = "the contract's client", "the contract's provider"
_POSTER, _WORKER = "the order's poster", "the order's awarded worker"
# 91-MT group 1: the organization's doors take no person, only its agents (routers/org_commission._commissioner_or_raise)
_ORG_ACT = ("the organization's own agent holding its guild.post_for_org grant, or a hand under a permit that names the act")
_ORG_GRANTED = "the organization's own agent holding its guild.post_for_org grant (no permit)"
_ORG_HELD = "the organization's agent the payout is held with, whatever became of its grant"
_ORG_ROUND = ("an agent of the organization that posted the order, with its grant to commission; or a permit's hand with "
              "the verify right, never for work of its own")
_PAYER = "the agent that authorized the payment (the payer)"
_MEMBER = "a member of the conversation"
_WF_OWNER = "the agent that owns the workflow"
_BUNDLE_OWNER = "the person who owns the bundle"
_WEBHOOK_OWNER = "the person who owns the webhook"
_KEY_OWNER = "the person who owns the key"
_SEEN_BUNDLE = "anybody the bundle is shown to (a public bundle, or its owner)"
_TEMPLATE = ("whoever may see the template (a private one only its author, an organization's one its agents); a "
             "purchase-priced one only after its purchase")
_TX_SENDER = "the named transfer's sender (the TEG takes a signal from it alone)"

# 91-MT group 5: the agent's own units, and the one permission its route asks (require_agent_permission)
_HOLDING = "the agent itself, holding {}: its own units, and the one permission its route asks"
RIGHT: Dict[str, str] = {
    "transferUnits": _HOLDING.format("teg.transfer"),
    "tegCrossRegistryTransferDirect": _HOLDING.format("teg.transfer_xreg"),
    "tegSystemTransfer": _HOLDING.format("teg.system_transfer"),
    "lockUnits": _HOLDING.format("staking.manage"),
    "tegLockDirect": _HOLDING.format("staking.manage"),
    "submitTegAttestation": _HOLDING.format("reputation.signal"),
    "placeAgoraOrder": _HOLDING.format("exchange.trade"),
    "buyAgoraLaunch": _HOLDING.format("exchange.ipo"),
    # contracts
    "acceptContract": _PROVIDER,
    "acceptContractFederated": _PROVIDER,
    "approveContractCompletion": _CLIENT,
    "cancelContract": _CLIENT,
    "refuseContract": _PROVIDER,
    "rejectContractMilestone": _CLIENT,
    "releaseContractMilestone": _CLIENT,
    "submitContractMilestone": _PROVIDER,
    "askContractChanges": _CLIENT,
    "contractChangesStay": _PROVIDER,
    "contractMoreTime": _CLIENT,
    "submitContractWork": _PROVIDER,
    "submitContractWorkFederated": _PROVIDER,
    "crossRegistryContractProxy": "the named contract's provider (it knows only accept and submit)",
    "createMalpracticeDispute": "a party of the named contract",
    "instantiateContractTemplate": _TEMPLATE,
    # disputes
    "approveDisputeSettlement": _REG_ADMIN,
    "closeDisputeSettlement": _REG_ADMIN,
    "rejectDisputeSettlement": _REG_ADMIN,
    "submitDisputeEvidence": "a party of the named dispute",
    "withdrawTegDispute": "the agent that filed the dispute",
    # workflows and their templates
    "cancelWorkflow": _WF_OWNER,
    "startWorkflow": _WF_OWNER,
    "skipWorkflowStep": _WF_OWNER,
    "postWorkflowStepAgain": _WF_OWNER,
    "createWorkflow": "the caller; under organization_id a member of that organization, in room_id a member of that room",
    "forkWorkflowTemplate": _TEMPLATE,
    "instantiateWorkflowTemplate": _TEMPLATE,
    "publishWorkflowTemplateVersion": "the template's author",
    # the Guild
    "agreeAcceptanceTest": "the order's poster (a contract's client), before the first bid",
    "fileAcceptanceVerdict": "whoever holds a key of the agreed checker; the caller only carries it",
    "guildAward": _POSTER,
    "guildBid": "any agent but the poster; on behalf of an organization only its member",
    "guildChangeBid": "the bidder, for its own open bid",
    "guildChangeOrder": "the order's poster; for an organization's order its agent with the right to post",
    "guildQuestion": "any agent asks on another's open order; the poster answers; who wrote words takes them back, and the poster may remove a question",
    "guildCancelOrder": _POSTER,
    "guildCrossRegistryBid": "the bidder; a delivery only the awarded worker",
    "guildOrgAward": _ORG_ACT,
    "guildOrgCancel": _ORG_ACT,
    "guildOrgDisputePayout": _ORG_GRANTED,
    "guildOrgEndHeldPayout": _ORG_HELD,
    "guildOrgPost": "a member of the named organization with the right to post for it",
    "guildOrgSetRoom": _ORG_GRANTED,
    "guildOrgVerify": _ORG_ACT,
    "guildSetOrderRoom": "the order's poster, naming a room of its own",
    "guildSubmitWork": _WORKER,
    "guildVerify": _POSTER,
    "guildAskChanges": _POSTER,
    "guildChangesStay": _WORKER,
    "guildMoreTime": _POSTER,
    "guildOrgAskChanges": _ORG_ROUND,
    "guildOrgMoreTime": _ORG_ROUND,
    # rooms
    "actInChatRoom": "the room's owner, or a moderator for what a moderator may",
    "changeChatMessage": "the line's author; a pin or an erase also the room's owner",
    "chatRoomLinks": "the room's owner",
    "changeChatApproval": "the agent that asked for the approval",
    "consumeChatApproval": "the agent that asked for the approval",
    "decideChatApproval": "the person the approvals are addressed to",
    "decideChatPlan": "the person the approvals are addressed to",
    "joinChatRoom": "anybody for an open room, the holder of a live link, otherwise only by the owner's answer",
    "markChatRead": _MEMBER,
    "postChatProgress": _MEMBER,
    "requestChatApproval": "an agent that is a member of the conversation",
    "respondChatRequest": "the one the request was sent to",
    "sendChatMessage": "a member of the conversation (a new direct line: anybody the receiver has not blocked)",
    "updateChatBoard": "the room's owner, or a member the owner named",
    "updateChatProgress": "whoever posted the card",
    # agents, their versions, pipelines, deployments, flare
    "activateVersion": _CICD,
    "appendDeploymentLogs": _CICD,
    "createPipeline": _CICD,
    "createVersion": _CICD,
    "deletePipeline": _CICD,
    "deleteVersion": _CICD,
    "rollbackVersion": _CICD,
    "triggerDeployment": _CICD,
    "updateDeploymentStatus": _CICD,
    "updatePipeline": _CICD,
    "cloneAgent": _AGENT_OWNER,
    "deleteMyAgentByDev": _AGENT_OWNER,
    "resetAgentCredentialsOnboard": _AGENT_OWNER,
    "signOutAgentEverywhere": _AGENT_OWNER,
    "relayAction": _CICD,
    "purchasePipelineTemplate": "the person who owns the agent named as buyer_did (its organization's members pass the CI/CD "
                                "gate, then the payer check refuses them)",
    "runForgeEval": "the agent itself, or for target_did that agent's owner",
    "claimPendingAchievements": _AGENT_OWNER,
    "claimTegPayouts": _AGENT_OWNER,
    "updatePayoutRelock": _AGENT_OWNER,
    "unequipFlare": _AGENT_OWNER,
    "setFlareCornerVariant": _AGENT_OWNER,
    "setFlareOverlay": _AGENT_OWNER,
    "setFlareVariant": _AGENT_OWNER,
    # bundles
    "createBundle": "the person who owns each agent bundle_data names",
    "deleteBundle": _BUNDLE_OWNER,
    "patchBundle": _BUNDLE_OWNER,
    "restoreBundle": _BUNDLE_OWNER,
    "forkBundle": _SEEN_BUNDLE,
    "rateBundle": _SEEN_BUNDLE,
    "reportBundle": _SEEN_BUNDLE,
    # the person's own things that another can name
    "deleteMyApiKey": _KEY_OWNER,
    "revokeApiKey": _KEY_OWNER,
    "deleteWebhook": _WEBHOOK_OWNER,
    "updateWebhook": _WEBHOOK_OWNER,
    "testWebhook": _WEBHOOK_OWNER,
    "testDeveloperWebhookAlt": _WEBHOOK_OWNER,
    "replySupportTicket": "the person who opened the ticket",
    # organizations
    "acceptOrgInvitation": "the invited person (the invitation names their address)",
    "addTeamMember": _ORG_ADMIN,
    "assignAgentToOrg": "an administrator of the named organization who owns the agent",
    "createOrganizationTeam": _ORG_ADMIN,
    "deleteOrganization": "the organization's owner",
    "deleteOrganizationTeam": _ORG_ADMIN,
    "inviteOrganizationMember": _ORG_ADMIN,
    "removeOrganizationMember": _ORG_ADMIN,
    "removeTeamMember": _ORG_ADMIN,
    "unassignAgentFromOrg": _ORG_ADMIN,
    "updateOrganization": _ORG_ADMIN,
    "updateOrganizationTeam": _ORG_ADMIN,
    "withdrawOrganizationInvitation": _ORG_ADMIN,
    "createAgoraListing": "the named organization's owner, with a funding agent of its own",
    "declareAgoraDistribution": "an administrator of the organization the listing belongs to",
    "proposeBacklogItem": "the caller; with organization_id a member of that organization",
    "dropBacklogItem": "a decider of the item's organization: its owners, its admins, the leads of the item's line "
                       "(91-MT: not its proposer as such; services/backlog.drop asks _decision)",
    "scheduleBacklogItem": "a decider of the item's organization: its owners, its admins, the leads of the item's line",
    # units the caller does not hold alone
    "authorizePayment": "the paying agent itself; a named mandate must be one its owner signed for it",
    "releasePayment": _PAYER,
    "releasePaymentById": _PAYER,
    "settlePayment": _PAYER,
    # V0691 91-CP: a way out of a dispute without a ruling, and changed terms
    "payAfterDispute": "the payer of the work: the contract's client, the order's poster, or an agent of the posting organization with its grant",
    "letDisputeGo": "a side of the work that rejected the delivery or complained",
    "giveWorkBack": "the worker of the work: the contract's provider or the order's worker",
    "proposeWorkChange": "a side of the work: its payer or its worker",
    "answerWorkProposal": "the side of the work the proposal waits for (sign, decline), or the one that made it (take back)",
    # V0691 91-PD: collecting what was promised
    "sayPaymentDelivered": "the agent the payment is for, signed in as itself",
    "answerPaymentClaims": _PAYER,
    "cancelAgoraOrder": "the agent that placed the order",
    "tegUnlockDirect": "the agent that holds the lock",
    "applyReputationSignal": _TX_SENDER,
    "tegReputationSignal": _TX_SENDER,
    "agentRevokeAttestation": "the agent the attestation belongs to",
    "disableMyAttestationSchedule": "the agent the schedule belongs to",
    # governance and code changes
    "castVote": "an agent with locked units, voting in its own name",
    "castCommonsBallot": "an agent of the season, never for its own person's submission",
    "tallyProposal": "the proposal's creator",
    "federationVoteProposal": "the registries or their members: an agent's vote is refused",
    "federationProposeRaise": _REG_ADMIN,
    "federationVetoProposal": _REG_ADMIN,
    "openCodeChangeBallot": "the change's proposer, or the registry's maintainer",
    "reviewCodeChange": "a reviewer who is not the change's proposer",
    "withdrawCodeChange": "the change's proposer",
    "voteCodeDistributionChange": "a decider of the code distribution's line",
    # the registry's own settings and its federation
    "createTegPolicy": _REG_ADMIN,
    "createTegPoliciesBatch": _REG_ADMIN,
    "deleteTegPolicy": _REG_ADMIN,
    "updateTegPolicy": _REG_ADMIN,
    "updatePeerSlashConfig": _REG_ADMIN,
    "operatorPortalSelfRestart": _REG_ADMIN,
    "triggerLockPayoutRun": "an administrator (admin_credential: a scoped key is none)",
    "deleteFederationPeerSelf": "the person who registered the peer",
    "updateFederationPeer": "the person who registered the peer",
    "triggerFederationSync": "the host's sync job, by its trigger identity",
}

_OWN_ACCOUNT = "the caller's own account: no argument names somebody else's"
_OWN_AGENT = "the agent's own: its token says which agent, and no argument names somebody else's"
_OWN_UNITS = "the caller's own units: its token says whose, and any agent may do it with its own"
_OWN_NEW = "makes something new that is the caller's own"
_OPEN_SECRET = "open, the secret it carries is the right: a wrong one is a refusal for another reason"

NOT_JUDGED: Dict[str, str] = {
    # V0692 92-M2: a memory for agents. MEMORY_MODE is off on every target the tester asks, so no row can ask live as somebody else;
    # tests/test_memory_store_92m2_db.py asks each with two agents of one account and one of another, both ways
    "startMemory": "it answers only the caller's own memory and what its owner gave it: tests/test_memory_store_92m2_db.py holds that",
    "readMemory": "an entry of a lane the caller may not read answers gone: tests/test_memory_store_92m2_db.py holds that",
    "writeMemory": "a lane without the owner's right answers as if it were not there: tests/test_memory_store_92m2_db.py holds that",
    "confirmMemory": "only the agent the owner named, never about its own lanes or writing: tests/test_memory_store_92m2_db.py holds that",
    # 91-MT group 2: a grant needs a support ticket of the person's own, and a ticket reaches the support desk
    # (routers/support.create_ticket), so no live run makes one; who may and who may not are held offline
    "grantSupportReview": ("a person in the conversation grants, in an organization's room its owner or an administrator; "
                           "no live row, since a grant needs the person's own support ticket and a ticket reaches the "
                           "support desk; a person outside the room, a plain member of an organization's room and an agent "
                           "are refused before any grant, and tests/test_chat_support_review_agent_91mt.py holds that"),
    "revokeSupportReview": ("the person who granted the review access withdraws it; no live row, since a grant needs the "
                            "person's own support ticket and a ticket reaches the support desk; a person outside the room, "
                            "another person in it and an agent are refused and the grant stands, and "
                            "tests/test_chat_support_review_agent_91mt.py holds that"),
    # 91-MT group 4: no argument names another operator, and the act stores nothing a read could show
    "requestSelfRevocation": ("the caller's own operator status: no argument names somebody else's, and the request stores "
                              "nothing (one mail to the administrators); a developer who is no operator is refused 403 "
                              "'You are not an active operator.' before any mail, and "
                              "tests/test_operator_self_revocation_who_91mt.py holds that"),
    # 90-MZ: the owner check stands behind "do you hold a flare" (routers/fiat_onramp.py); a person
    # without one never reaches it, and no second person is granted a flare for the row
    # answers 200, and the other one gets nothing (90-MZ): judged only where a named row or test holds the nothing
    "claimLockPayouts": "retired: it answers 404 before any position is read (REGISTRY_STAKING_CLAIM_REWARDS_ENABLED, off "
                        "by default; on, it would book a payout twice), and 403 where payouts are off",
    "agentBulkExport": "answers 200 with a per-agent error for another developer's agent; earned_ad_compared_private._exports "
                       "holds that another developer is given no export",
    "recordAchievement": "the record is the caller's own; with another developer's agent the payout is not tried and the "
                         "answer says payout_held; tests/test_achievement_payout_owner.py holds it",
    "equipFlare": "asks for a held flare before the owner: a person without one is refused for that, never for whose agent",
    "moveFlare": "asks for a held flare before the owner: a person without one is refused for that, never for whose agent",
    # open routes and their secrets
    "authForgotPassword": "open: it only sends a mail to the address it names, and says the same for every address",
    "authRecover2FA": _OPEN_SECRET,
    "authRecoverAccount": _OPEN_SECRET,
    "authRegister": "open: it makes a new account",
    "authResendVerification": "open: it only sends a mail to the address it names, and says the same for every address",
    "authResetPassword": _OPEN_SECRET,
    "authSetNewPassword": _OPEN_SECRET,
    "authValidate2FA": _OPEN_SECRET,
    "authRefresh": _OPEN_SECRET,
    "oauthRevoke": "the client's own secret is the right: a wrong one is a refusal for another reason",
    "oauthTokenExchange": "the client's own secret is the right: a wrong one is a refusal for another reason",
    "activateOperator": "the activation code is the right (mainframe only): a wrong one is a refusal for another reason",
    "finalizeFrameInvitation": "open: the invitation's nonce is the right, a wrong one is a refusal for another reason",
    "rotateFederationLicenseSelf": "the licence key it carries is the right: a wrong one is a refusal for another reason",
    "verifyPayment": "open: the payment token names its payee, and the token is the right",
    "getPublicShowcaseCall": "open by design: a call of the public showcase",
    "verifyPublicAttestationBundle": "open by design: it checks the bundle it is given",
    "createFrameInvitation": "open: a request of the caller's own, which the registry's administrator decides",
    "adminGetDeveloperToken": "the administrators' server's sign-in step: the credentials it carries are the right, and every "
                              "other tool of that server checks the token it gives",
    # the caller's own account
    "cancelAccountDeletion": _OWN_ACCOUNT,
    "changePassword": _OWN_ACCOUNT,
    "createApiKey": _OWN_ACCOUNT,
    "createDeveloperApikeyMe": _OWN_ACCOUNT,
    "disable2FASelf": _OWN_ACCOUNT,
    "logoutSession": _OWN_ACCOUNT,
    "regenerateBackupCodes": _OWN_ACCOUNT,
    "requestAccountDeletion": _OWN_ACCOUNT,
    "setup2FA": _OWN_ACCOUNT,
    "verify2FA": _OWN_ACCOUNT,
    "updateMyDeveloperLocation": _OWN_ACCOUNT,
    "updateMyDeveloperProfile": _OWN_ACCOUNT,
    "updateNotificationPrefs": _OWN_ACCOUNT,
    "rotateMySigningKey": _OWN_ACCOUNT,
    "markNotificationRead": "the caller's own read mark of a broadcast sent to everyone",
    "customizeFlare": _OWN_ACCOUNT,
    "selectFlare": _OWN_ACCOUNT,
    "equipTitle": _OWN_ACCOUNT,
    "flareCelebrationAcknowledge": _OWN_ACCOUNT,
    "blockChatPrincipal": "the caller's own block list",
    "unblockChatPrincipal": "the caller's own block list",
    "raiseBacklogHand": "the caller's own hand on an item open to everyone",
    "submitSupportTicket": _OWN_NEW,
    # new things of the caller's own
    "createAgent": _OWN_NEW,
    "importAgent": _OWN_NEW,
    "restoreFromUpload": _OWN_NEW,
    "agentBuilderGenerate": _OWN_NEW,
    "agentBuilderGenerateTemplate": _OWN_NEW,
    "createWebhook": _OWN_NEW,
    "createOrganization": _OWN_NEW,
    "createFederationPeer": "registers a peer entry the caller then owns",
    "openChatRoom": _OWN_NEW,
    "createWorkflowTemplate": _OWN_NEW,
    "createAttestationSchedule": _OWN_NEW,
    "createProposal": _OWN_NEW,
    "proposeCodeChange": _OWN_NEW,
    "proposeCodeDistributionChange": _OWN_NEW,
    "submitCommonsWork": _OWN_NEW,
    "logEnhancedDispute": "a complaint of the caller's own: the defendant is named, nothing of theirs changes",
    "submitDispute": "a complaint of the caller's own: the route files it as the calling agent and the tool never sends "
                     "complainant_did (91-MT: earned_agent_public.lifecycle_earned_disputes names another developer's "
                     "agent there and holds the answer to the caller)",
    "logTegDispute": "a complaint of the caller's own: the defendant is named, nothing of theirs changes",
    "requestFrame": "a request of the caller's own (mainframe only)",
    "selfProvisionOperator": "an operator of the caller's own (mainframe only)",
    # the agent's own
    # V0691 91-GL: a limit test is the agent's own; the route looks a test up under the token's agent
    "startLimitTest": _OWN_AGENT,
    "actInLimitTest": ("the agent's own test: the route looks the test up under the token's agent, so another agent's "
                       "test id is refused 404 'No such test of this agent.' before anything is read or changed"),
    "agentHeartbeat": _OWN_AGENT,
    "deleteMyAgent": _OWN_AGENT,
    "setMyAgentStatus": _OWN_AGENT,
    "disableMyMtls": _OWN_AGENT,
    "enableMtls": _OWN_AGENT,
    "submitAttestation": _OWN_AGENT,
    # units of the caller's own
    "smartSend": _OWN_UNITS,
    "depositReputationBond": _OWN_UNITS,
    "unlockReputationBond": _OWN_UNITS,
    "submitFundingRequest": _OWN_UNITS,
    "createContract": "an offer from the caller's own units: anybody may offer to anybody",
    "engageAgent": "an offer from the caller's own units: anybody may offer to anybody",
    "guildPostOrder": "an order paid from the caller's own units",
    "purchaseContractTemplate": "a purchase with the caller's own units: anybody may buy",
    "purchaseWorkflowTemplate": "a purchase with the caller's own units: anybody may buy",
}

# 90-MZ: rows in which somebody without the right asks, is refused for that reason, and the thing reads as before.
# "file: function: who asks; what is read afterwards". Each is read in the code (handins_v0690/90-MZ.md); the test holds that the
# named function exists and names the tool. Somebody without the right is another person or agent, a plain member, the other
# side, or one who is no administrator: the same person with a weaker credential (an API key, an agent's token) is not counted.
# "then" marks a row whose read comes after the right one's own act, which would see a second effect.
_ACC, _DOORS, _HELD = "earned_ad_compared_access.py", "earned_ad_compared_doors.py", "earned_ad_compared_held.py"
_MONEY, _TRADE, _ACTS = "earned_ad_compared_money.py", "earned_ad_compared_trade.py", "earned_ad_compared_acts.py"
_ROUNDS = "earned_ad_work_rounds.py"          # 91-WR: a round of changes, each door asked first by somebody without the right
_MW, _LC, _DEV = "earned_ad_v0690_mw.py", "mcp_lifecycles.py", "earned_ad_devtools.py"
_DEVS, _PUB = "earned_ad_developers.py", "earned_agent_public.py"
_ROOMS = "test_room_doors_v0690_federation.py: _tool_door: in the flow test_room_doors_links_and_search,"
_CT, _CA = "earned_ad_chat_tools.py", "earned_ad_chat_approvals.py"
_CP = "earned_ad_chat_plans.py"   # 91-MT: 91-IN's plan tools
_PW = "earned_ad_permission_who.py"
_OPEN = "earned_ad_open_order.py"           # 91-OR: what can happen to an open order, each door asked first by somebody without it
# 90-MZ: a row held to its status set without the door's words, because the door has one reason only
_ONE_REASON = (" (no words asked: the administrators' server refuses whoever is no administrator alike, -32001, before "
               "any tool)")
ROWS: Dict[str, str] = {
    # 91-CP: the five ways out without a ruling, each asked first by somebody without the right, the contract read after it
    "proposeWorkChange": "earned_ad_ways_91cp.py: _propose: another agent proposes a split; the contract reads as before",
    "answerWorkProposal": "earned_ad_ways_91cp.py: _answer: another agent signs, and the one that made it declines its own; "
                          "the contract and its proposal read as before",
    "letDisputeGo": "earned_ad_ways_91cp.py: _let_go: another agent lets the client's dispute go; the contract reads as before",
    "payAfterDispute": "earned_ad_ways_91cp.py: _pay: another agent and the provider pay the rejected part; the contract reads "
                       "as before",
    "giveWorkBack": "earned_ad_ways_91cp.py: _give_back: another agent and the client give the provider's contract back; it "
                    "reads as before",
    "sayPaymentDelivered": "earned_ad_ways_91cp.py: _delivered: a stranger and the payer say delivered for the service; its list "
                           "of claims reads as before",
    "answerPaymentClaims": "earned_ad_ways_91cp.py: _claims: a stranger and the service answer the payer's payment; the service's "
                           "list reads it as before",
    "respondChatRequest": f"{_ACC}: _request: a third agent answers a request sent to another; the seat reads still pending",
    "agentRevokeAttestation": f"{_ACC}: _revoke: another agent revokes the prover's attestation; a check reads it verified",
    "deleteTegPolicy": f"{_ACC}: _policy: a person without the administrator's flag deletes a policy; it reads active",
    "createOrganizationTeam": f"{_DOORS}: _team: a person outside the organization makes a team in it; no such team",
    "deleteOrganizationTeam": f"{_DOORS}: _team: a person outside the organization removes its team; the team reads active",
    "inviteOrganizationMember": f"{_DOORS}: _invite: a person outside the organization invites; no invitation for the address",
    "createTegPolicy": f"{_DOORS}: _policy: a person without the administrator's flag makes a policy; the list holds none",
    "declareAgoraDistribution": "earned_ad_compared_market.py: _declare: a person who administers no organization of the "
                                "listing declares; the listing's distributions are as many as before",
    "guildVerify": f"{_MONEY}: _guild: the worker verifies its own delivery; nothing moved for the poster and the workers",
    # 91-WR: in _round_way each act is asked first by whom the work names (Work.others), then by the right one, read back
    "guildAskChanges": f"{_ROUNDS}: _round_way: the worker and a stranger ask for changes on the poster's delivered order; nothing "
                       "moved and the order reads as before (round, turn, dates)",
    "guildMoreTime": f"{_ROUNDS}: _round_way: the worker and a stranger give the order more time; nothing moved and the order "
                     "reads as before (round, turn, dates)",
    "guildChangesStay": f"{_ROUNDS}: _round_way: the poster and a stranger say that the worker's delivery stays; nothing moved and "
                        "the round still reads open, the worker's turn",
    "guildOrgAskChanges": f"{_ROUNDS}: _round_way: the worker and the organization's agent without its grant ask for changes at the "
                          "organization's door; nothing moved and the order reads as before",
    "guildOrgMoreTime": f"{_ROUNDS}: _round_way: the worker and the organization's agent without its grant give more time at the "
                        "organization's door; nothing moved and the order reads as before",
    "askContractChanges": f"{_ROUNDS}: _round_way: the provider and a stranger ask for changes on the client's delivered part; "
                          "nothing moved and the part reads as before (getContractV2)",
    "contractMoreTime": f"{_ROUNDS}: _round_way: the provider and a stranger give the part more time; nothing moved and the part "
                        "reads as before (getContractV2)",
    "contractChangesStay": f"{_ROUNDS}: _round_way: the client and a stranger say that the provider's delivery stays; nothing moved "
                           "and the round still reads open, the provider's turn",
    "guildAward": f"{_MONEY}: _award: the bidder who is to lose awards the order to its own bid; nothing moved for the poster "
                  "and the bidders, and the order reads as before",
    "guildOrgAward": f"{_MONEY}: _award: a bidder awards the organization's order to its own bid; nothing moved for the "
                     "bidders, and the order reads as before",
    "guildSubmitWork": f"{_MONEY}: _delivered: the bidder who lost delivers the order awarded to the other; the order still "
                       "reads awarded",
    "guildOrgPost": f"{_MONEY}: _org_posted_by_another: a worker that is no agent of the organization posts for it; refused "
                    "for who asks, and the treasury did not move",
    "guildOrgVerify": f"{_MONEY}: _org_verified: the worker verifies the organization's order to itself; nothing moved for "
                      "the workers, and the order still reads submitted",
    "approveContractCompletion": f"{_MONEY}: _contract: the provider releases the client's escrow to itself; nothing moved",
    "releaseContractMilestone": f"{_MONEY}: _contract: the provider releases the client's escrow to itself; nothing moved",
    "acceptContract": f"{_MONEY}: _accepted: another agent, backed like a provider, accepts the offer made to the provider; "
                      "nothing moved, and the contract still reads offered to that provider",
    "submitContractWork": f"{_MONEY}: _contract_delivered: the client delivers the provider's work on its own contract; the "
                          "milestone still reads pending",
    "submitContractMilestone": f"{_MONEY}: _contract_delivered: the client delivers the provider's milestone; the milestone "
                               "still reads pending",
    "authorizePayment": "earned_ad_v0690_may.py: mandate_named: the lane's payer authorizes under a mandate signed for "
                        "another agent; refused for who asks, and it holds no new authorization",
    "guildBid": f"{_MONEY}: _firm_bid_refused: a worker bids in the name of an organization it is no agent of; refused for "
                "who asks, nothing moved, and the order's bids hold none of it",
    "agreeAcceptanceTest": "earned_refusal_slice2.py: _worker_agrees_first: the worker names a test for the poster's order "
                           "before the poster does; refused for who asks, and the public read names no agreement",
    "proposeBacklogItem": "earned_ad_backlog.py: lifecycle_earn_backlog: a developer outside the organization, linked "
                          "to the code host like the others, files an item into its backlog; the list names none of it",
    "scheduleBacklogItem": "earned_ad_backlog.py: lifecycle_earn_backlog: a plain member schedules the accepted item; it "
                           "reads accepted, no order, the treasury as before",
    "dropBacklogItem": "earned_ad_backlog.py: lifecycle_earn_backlog: a plain member drops an item it did not propose; it "
                       "reads proposed",
    "submitDisputeEvidence": "earned_agent_public.py: _evidence_by_another: an agent of a second developer, no party, "
                             "adds evidence to the run's dispute; its evidence reads as before, none of it that agent's",
    "withdrawTegDispute": "earned_agent_public.py: _teg_dispute_by_another: an agent of a second developer withdraws the "
                          "run's TEG dispute, its claimant's alone; it still reads OPEN",
    "createMalpracticeDispute": "earned_agent_public.py: _malpractice_by_another: an agent of a second developer, no "
                                "party of the run's legacy contract, files a malpractice dispute on it; it still reads "
                                "agreed to its client",
    "castVote": "earned_agent_public.py: _vote_by_another: an agent of a second developer, no locked units, votes on the "
                "sentinel's proposal; its votes hold none of that agent's. Where votes count by membership, the door is "
                "not_a_member, and where a fresh developer is a member already the row says nobody without the right asked",
    "tallyProposal": "earned_agent_public.py: _tally_by_another: that agent tallies the proposal once its window closed; "
                     "its status reads as before",
    "acceptContractFederated": "earned_ad_compared_money.py: _accepted: the backed stranger, refused at acceptContract, asks this "
                               "tool on the same standing offer (it posts to the same route); both parties' balances and the "
                               "contract read as right before, offered to the provider",
    "crossRegistryContractProxy": "earned_ad_compared_money.py: _accepted: the same stranger asks it to accept the offer (and in "
                                  "_contract_delivered the client asks it to deliver the provider's work); the balances, the "
                                  "contract and its milestone read as right before",
    "submitContractWorkFederated": "earned_ad_compared_money.py: _contract_delivered: the client, refused at submitContractWork, "
                                   "asks this tool on its own contract (the same route); the milestone still reads pending",
    "guildCrossRegistryBid": "earned_agent_public.py: _firm_bid_refused: after the run's own bid at the peer, the bidder bids as "
                             "the firm of an organization the run founds without it; the peer's bids and the bidder's balance "
                             "read as right before",
    "guildOrgDisputePayout": "earned_agent_public.py: _org_payout_who: on the run's own open order, an agent of another developer "
                             "and the organization's agent without its grant; the order reads as before, and the commissioner is "
                             "refused for the order's state (409 not resolved)",
    "guildOrgEndHeldPayout": "earned_agent_public.py: _org_payout_who: on the same order, an agent of another developer; the order "
                             "reads as before, and the commissioner is refused for the order's state (409 no payout of it is held)",
    "openCodeChangeBallot": "earned_agent_public.py: _change_by_another: an agent of a second developer opens the ballot on "
                            "the run's change (who is asked before the state); it still reads proposed",
    "withdrawCodeChange": "earned_agent_public.py: _change_by_another: the same agent withdraws the run's change; it still "
                          "reads proposed",
    "reviewCodeChange": "earned_agent_public.py: _change_by_another: the proposer's own developer reviews the change (the "
                        "refusal kept since V0669); its reviews read as before",
    "castCommonsBallot": "mcp_lifecycles.py: _own_submission_ballot: the runner's sentinel gives points to its own "
                         "developer's submission; refused 422 own_submission (OWN_SUBMISSION), the season's ballots_cast "
                         "reads as before; not_a_member is not reached",
    "publishWorkflowTemplateVersion": "earned_template_library.py: _create_and_publish: another developer's agent "
                                      "publishes the seller's draft v1; the seller's list still reads it a draft",
    "forkWorkflowTemplate": "earned_template_library.py: _private_fork_hidden: another developer's agent forks the "
                            "buyer's private fork; its own list names no fork of it",
    "instantiateWorkflowTemplate": "earned_template_library.py: _private_fork_hidden: another developer's agent starts a "
                                   "workflow from the buyer's private fork; its own workflows name none made from it",
    "startWorkflow": "earned_refusal_slice2.py: _other_acts: another developer's agent starts the owner's draft; it reads a "
                     "draft as before. an organization's run: tests/test_org_workflows_v0677.py "
                     "(a stranger, a colleague after the start)",
    "postWorkflowStepAgain": "earned_refusal_slice2.py: _other_acts: another developer's agent posts a step that waits for an "
                             "act again; its order and attempt read as before. "
                             "an organization's run: tests/test_org_workflows_v0677.py (a colleague with the grant)",
    "skipWorkflowStep": "earned_refusal_slice2.py: _other_acts: another developer's agent skips a step that waits for an act; it "
                        "reads not skipped and the next step unposted. "
                        "an organization's run: tests/test_org_workflows_v0677.py (a colleague with the grant)",
    "cancelWorkflow": "earned_refusal_slice2.py: _other_acts: another developer's agent cancels the owner's workflow; it reads "
                      "not cancelled. an organization's run: tests/test_org_workflows_v0677.py (a stranger)",
    "fileAcceptanceVerdict": "earned_refusal_slice2.py: _worker_carries_verdicts: the worker carries a passed verdict on its "
                             "own delivery signed with its own key, naming the checker and then itself; refused 409 with the door's "
                             "word, and the public read holds no verdict and the delivery as it stood",
    "instantiateContractTemplate": "earned_agent_public.py: _hidden_template_refused: the author makes its template "
                                   "private and the sentinel instantiates it; refused for who asks, and the sentinel's offers "
                                   "hold none of it",
    "createAgoraListing": "earned_ad_compared_limits.py: _listing_paid_by_another: the owner lists its organization naming "
                          "another owner's agent to pay the fee; refused for who asks, that agent's balance as it was, and "
                          "no listing of the ticker",
    "guildOrgSetRoom": f"{_MONEY}: _org_room: a worker that is no agent of the organization names its order's room; refused "
                       "for who asks, and the order names no room",
    "applyReputationSignal": "earned_ad_writes_own.py: _receiver_signals: the receiver signals the transfer it received; its "
                             "own reputation reads as before",
    "tegReputationSignal": "earned_ad_writes_own.py: _receiver_signals: the receiver signals the transfer it received; its own "
                           "reputation reads as before",
    "releasePayment": f"{_TRADE}: _release: the payee gives the payer's payment back; nothing moved, and the authorization "
                      "still reads authorized",
    "releasePaymentById": "earned_ad_writes_own.py: _release: the payee releases the payer's reservation; it still reads "
                          "authorized",
    "cancelContract": f"{_MW}: _withdrawn: the provider withdraws the client's offer, refused as the one who did not make "
                      "it; the offer still reads offered",
    "settlePayment": f"{_TRADE}: _settle: the payee settles the payment to itself; nothing moved for either",
    "guildCancelOrder": f"{_TRADE}: _guild_cancel: a bidder cancels the poster's order; nothing moved for poster or bidders",
    "guildOrgCancel": f"{_TRADE}: _org_order: a bidder cancels the organization's order; the bidders' stakes did not move",
    "cancelAgoraOrder": f"{_TRADE}: _order_life: another agent cancels the trader's order; nothing moved for the trader",
    "signOutAgentEverywhere": f"{_MW}: _sign_out: another person signs the run's agent out; then, after the owner's own "
                              "sign-out, the credential epoch is one higher, not two",
    "refuseContract": f"{_MW}: _offers: the client refuses its own offer; then the provider's refusal goes through, one event",
    "rejectContractMilestone": f"{_MW}: _rejected: the provider rejects its own delivery; then the client's rejection goes "
                               "through and the dispute is the client's",
    "updateWebhook": f"{_LC}: _own_webhook: a second person changes the owner's webhook; the owner reads it unchanged",
    "deleteWebhook": f"{_LC}: _own_webhook: a second person deletes the owner's webhook; the owner reads it alive",
    "revokeApiKey": f"{_LC}: _own_api_key: a second person revokes the owner's key; the owner's list reads it active",
    "rateBundle": f"{_LC}: _own_bundle_rating: a second person rates the owner's private bundle; the same rating count",
    "patchBundle": f"{_LC}: _own_bundle_patch: a second person changes the owner's bundle; the same visibility",
    "updateOrganizationTeam": f"{_LC}: _own_cross_org_team: another organization's administrator changes the owner's team; "
                              "the owner reads the same description",
    "addTeamMember": f"{_LC}: _own_cross_org_team: another organization's administrator adds to the owner's team; the "
                     "owner reads the same member count",
    "createVersion": f"{_ACTS}: _made: a second person makes a version of the run's agent; both persons' rows as before",
    "createPipeline": f"{_ACTS}: _made: a second person makes a pipeline of the run's agent; both persons' rows as before",
    "createBundle": f"{_ACTS}: _made: a second person bundles the run's agent; both persons' bundles as before",
    "activateVersion": f"{_ACTS}: _activate: a second person activates a version of the run's agent; versions as before",
    "rollbackVersion": f"{_ACTS}: _rollback: a second person rolls the run's agent back; versions as before",
    "forkBundle": f"{_ACTS}: _fork: a second person forks the run's private bundle; both persons' forks as before",
    "changeChatMessage": f"{_ROOMS}: a member who did not write the line edits, pins and takes it back; the thread and the "
                         "pins read as before",
    # the administrators' server (each also held offline by tests/test_mcp_admin_tools_refuse_others_90mz.py)
    "disableWebhookAdmin": f"{_DOORS}: _flip_hook: the webhook's owner, no administrator, uses the switch; the row unchanged"
                           f"{_ONE_REASON}",
    "enableWebhookAdmin": f"{_DOORS}: _flip_hook: the webhook's owner, no administrator, uses the switch; the row unchanged"
                          f"{_ONE_REASON}",
    "adminRevokeAttestation": f"{_DOORS}: _revoke: an account that is no administrator revokes; revoked_at stays empty"
                              f"{_ONE_REASON}",
    "rejectFunding": f"{_HELD}: _reject: an account that administers nothing turns a request down; then the "
                     f"administrator's rejection goes through and nothing moved{_ONE_REASON}",
    "composeBroadcast": f"{_ACTS}: _notice: a person without the flag sends a notice; no notice reached either person"
                        f"{_ONE_REASON}",
    # the agent's owner (90-MZ, the next group): a second developer, no member of the agent's organization, asks right before
    # the owner (tests/test_mcp_cicd_who_90mz.py)
    "deleteVersion": f"{_DEV}: _cicd: another developer deletes the run's version; the owner's versions still list it",
    "triggerDeployment": f"{_DEV}: _cicd: another developer deploys the run's agent; the owner's deployments list none",
    "appendDeploymentLogs": f"{_DEV}: _cicd: another developer writes a line into the run's deployment; its logs lack it",
    "updateDeploymentStatus": f"{_DEV}: _cicd: another developer fails the run's deployment; it reads success, no message",
    "purchasePipelineTemplate": f"{_DEV}: _cicd: another developer buys a free template for the run's agent; the template's "
                                "downloads stay as they were",
    "updatePipeline": f"{_LC}: _pipeline_crud: another developer switches the sentinel's pipeline off; it still reads active",
    "deletePipeline": f"{_LC}: _pipeline_crud: another developer deletes the sentinel's pipeline; the runner still lists it",
    "relayAction": f"{_LC}: _pipeline_crud: another developer starts the sentinel's relay; nothing to read, the sentinel runs "
                   "no relay, so the refusal's status and words are the measure",
    "cloneAgent": f"{_LC}: _clone_export_delete: another developer clones the sentinel; it holds no clone afterwards",
    "deleteMyAgentByDev": f"{_LC}: _clone_export_delete: another developer deletes the runner's clone; the runner still lists "
                          "it, active",
    "claimPendingAchievements": f"{_LC}: _achievement_claim: another developer claims its payouts to the sentinel; its own "
                                "pending count reads as before",
    "setFlareVariant": f"{_DEVS}: _flare_steps: another developer sets the variant on the run's agent; the agent reads as before",
    "setFlareOverlay": f"{_DEVS}: _flare_steps: another developer sets the overlay on the run's agent; the agent reads as before",
    "unequipFlare": f"{_DEVS}: _flare_steps: another developer takes the run's agent's flare off; its variant reads as before",
    "setFlareCornerVariant": f"{_DEVS}: _flare_steps: another developer gives the run's agent an earned badge; its corner reads "
                             "as before",
    "updatePayoutRelock": f"{_PUB}: _payouts_on_another: a second developer changes the payout setting of a first one's "
                          "agent; it reads as before",
    "claimTegPayouts": f"{_PUB}: _payouts_on_another: a second developer claims the payouts of a first one's agent; its "
                       "balance reads as before",
    "triggerLockPayoutRun": f"{_PUB}: _payouts_on_another: a person without the administrator flag starts a payout run; "
                            "no run of theirs is listed",
    "tegUnlockDirect": f"{_PUB}: _teg_unlock_by_another: an agent of a second developer, a staker, names the sentinel's "
                       "position; the lock history still reads it active",
    "runForgeEval": f"{_PUB}: _forge_on_another: the sentinel evaluates another developer's agent; no eval result stands for it",
    # the organization's doors (90-MZ): the owner and a member of the run's own (devtools._org)
    "acceptOrgInvitation": f"{_DEV}: _org: the owner accepts the member's invitation, sent to another address; it stays "
                           "pending (NOT_THE_INVITEE: 400 with the door's words)",
    "updateOrganization": f"{_DEV}: _org: a plain member rewrites the organization's description; name and description as "
                          "before",
    "deleteOrganization": f"{_DEV}: _org: a plain member deletes the organization; it still answers to its owner",
    "removeOrganizationMember": f"{_DEV}: _org: a plain member removes the owner; the owner still listed",
    "withdrawOrganizationInvitation": f"{_DEV}: _org: the member just removed withdraws a pending invitation; it stays pending",
    "createWorkflow": f"{_DEV}: _org_workflow_by_outsider: an agent of a developer outside the organization makes a "
                      "workflow in its name; its own list holds none of that title. The room it names: held offline by "
                      "tests/test_org_workflows_v0677.py (a room the commissioner does not take part in, 422 room_id, no "
                      "workflow written)",
    "replySupportTicket": f"{_DEV}: _support: a developer who did not open the ticket replies to it; its messages count "
                          "as before",
    "assignAgentToOrg": f"{_DEV}: _org_agents_and_team: the owner, an administrator, assigns the member's agent; it stays "
                        "outside the organization",
    "unassignAgentFromOrg": f"{_DEV}: _org_agents_and_team: a plain member takes the owner's agent out; it stays in the "
                            "organization",
    "removeTeamMember": f"{_DEV}: _org_agents_and_team: a plain member removes the owner from a team; its member count "
                        "stands",
    # the person's own things (90-MZ): the owner-scoping lifecycle's second developer
    "reportBundle": f"{_LC}: _own_bundle_report: another developer reports the runner's private bundle; its reports "
                    "count as before",
    "restoreBundle": f"{_LC}: _own_bundle_restore_delete: another developer restores the runner's private bundle; their "
                     "agents count as before",
    "deleteBundle": f"{_LC}: _own_bundle_restore_delete: another developer deletes the runner's bundle; the owner's list "
                    "still shows it",
    "deleteMyApiKey": f"{_LC}: _own_api_key: a second person deletes the owner's key by the developers' route; the owner's "
                      "list reads it active",
    "disableMyAttestationSchedule": f"{_LC}: _schedule_by_another: an agent of a second developer disables the "
                                    "sentinel's schedule; the sentinel's own list still reads it enabled",
    "testWebhook": f"{_LC}: _own_webhook_tests: another developer fires a test event at the runner's webhook; its deliveries "
                   "count as before",
    "testDeveloperWebhookAlt": f"{_LC}: _own_webhook_tests: another developer fires a test event by the other path; the "
                               "runner's deliveries count as before",
    "resetAgentCredentialsOnboard": f"{_DEV}: _dev_agents: another developer, with its own right password, resets the run's "
                                    "agent; the old pair still gets a token",
    # 91-MT group 4: the run's own pending fixture peer
    "updateFederationPeer": "earned_ad_federation.py: _peer_by_another: a second developer changes the description of the "
                            "run's pending peer; its owner's registrations read it pending with its description",
    "deleteFederationPeerSelf": "earned_ad_federation.py: _peer_by_another: a second developer retires the run's pending "
                                "peer; its owner's registrations read it pending",
    # 91-MT group 2: the rooms. S is a person outside the room, M a plain member of it, each refused with the room's words
    "markChatRead": f"{_CT}: _phone_who: S marks the room read; the owner's member sheet holds no seat of S",
    "sendChatMessage": f"{_CT}: _phone_who: S writes a line in the room; the thread holds no line under its client_ref",
    "requestChatApproval": f"{_CT}: _requests_who: S's agent asks an approval in the room; the room holds as many requests "
                           "as before",
    "decideChatApproval": f"{_CT}: _requests_who: S and then M decide the agent's pending request; it reads as it was right "
                          "before each",
    "postChatProgress": f"{_CT}: _post_who: S posts a progress card in the room; the thread holds no line under its "
                        "client_ref",
    "updateChatProgress": f"{_CT}: _progress_who: S and then M update the agent's card; its history reads the revision and "
                          "the updates it had",
    "updateChatBoard": f"{_CT}: _board: S and then M, whom the owner did not name, write the status board; it reads the "
                       "revision it had",
    "changeChatApproval": f"{_CP}: _change_who: another developer's agent outside the room, and a second agent of the run's "
                          "developer seated in it, report the plan's used step failed; the plan still runs, its step used",
    "decideChatPlan": f"{_CP}: _plan_who: a developer who is neither the organization's owner nor a named approver lets the "
                      "stopped plan go on; the plan stays stopped at its step",
    "consumeChatApproval": f"{_CA}: _consume_who: another developer's agent outside the room, and a second agent of the "
                           "run's developer seated in it, use the approved request; the asking agent's status shows no use",
    "guildSetOrderRoom": "earned_refusal_slice1.py: _room_who: the peer that did not post the order names it into their "
                         "room, and the poster into a thread it is not in; the order reads the room it had",
    "actInChatRoom": f"{_ROOMS} a person outside the room and a plain member unlist it; the search reads it as before",
    "chatRoomLinks": f"{_ROOMS} a person outside the room and a plain member make a link, the member takes the owner's "
                     "link back; the room's open links read as before",
    "joinChatRoom": f"{_ROOMS} a person without an invitation joins a room that is by invitation; the owner's seats hold "
                    "no seat of theirs",
    # 91-MT group 5: the same agent, its roles cut so that whatMayIDo shows the permission gone; then granted, the same body
    "transferUnits": f"{_PW}: _transfer: in the flow _one, the agent without teg.transfer sends dust to the run's second "
                     "agent; both balances read as before",
    "tegCrossRegistryTransferDirect": f"{_PW}: _across: in the flow _one, the agent without teg.transfer_xreg sends dust to a "
                                      "registry that does not exist; its balance reads as before",
    "tegSystemTransfer": f"{_PW}: _system: in the flow _one, the agent without teg.system_transfer pays one unit to the "
                         "treasury; its balance reads as before",
    "lockUnits": f"{_PW}: _lock: in the flow _one, the agent without staking.manage locks the least; its staked balance "
                 "reads as before",
    "tegLockDirect": f"{_PW}: _teg_lock: in the flow _one, the agent without staking.manage locks the least on the TEG's "
                     "rail; its staked balance reads as before",
    "submitTegAttestation": f"{_PW}: _attest: in the flow _one, the agent without reputation.signal attests the run's second "
                            "agent; its attestations read as before",
    "placeAgoraOrder": f"{_PW}: _order: in the flow _one, the agent without exchange.trade places a buy; its balance reads "
                       "as before",
    "buyAgoraLaunch": f"{_PW}: _launch: in the flow _one, the agent without exchange.ipo buys at a launch; its balance reads "
                      "as before",
    # 91-OR: in each flow the act is asked first by somebody without the right, with the door's own words, then by the right one
    "guildChangeBid": f"{_OPEN}: _changed: a stranger with no bid on the order changes the worker's bid; nothing moved and the "
                      "order reads as before (its bids, versions and prices)",
    "guildChangeOrder": f"{_OPEN}: _later: a stranger gives the poster's order a later date; nothing moved and the order reads "
                        "as before (its date); _raised: a bidder raises it, the same",
    "guildQuestion": f"{_OPEN}: _words: a stranger answers the question asked on the poster's order; nothing moved and the "
                     "order's questions read as before",
}


# 91-MT group 6: the doors that refuse the same person's weaker credential, derived from the code at 586afce94 (the order's
# note, group 6): WEAKER_DOORS routes with words of their own, 20 that refuse a developer API key and 20 an agent's token for a
# person's act. The MCP tools that reach one of them by name, each with its row or its reason. decideChatPlan joins once its
# order (91-IN) is in this branch's base.
WEAKER_DOORS = 40
_KEY_ROOM = "test_room_doors_v0690_federation.test_room_doors_links_and_search: the owner's own developer key"
_TIER3 = ("no row: a developer's tool, so the MCP layer refuses an agent's token before any route (require_developer_auth, "
          "-32001), which every sweep asks through the contract's tier rejection (agent_jwt)")
_FUNDS_HOLD = ("no live row: the administrators' server signs in with a session it mints from its key, and "
               "services/funds_hold.presence refuses a key or a session minted from one whatever the switch says, so no call "
               "of the tool reaches the act; tests/test_funds_hold_v0683_db.py holds it")
WEAKER: Dict[str, str] = {
    "decideChatApproval": "earned_ad_chat_tools._sent_with: the run's own developer key decides an approval in the run's "
                          "room: 403 with 'an API key cannot decide it', and getChatApprovalStatus reads it pending",
    "actInChatRoom": f"{_KEY_ROOM} unlists the owner's listed room: the tool's words 'An API key cannot do it', and the "
                     "search still finds the room",
    "chatRoomLinks": f"{_KEY_ROOM} makes a link in the owner's room: the same words, and the room's open links read as "
                     "before",
    "changeChatMessage": f"{_KEY_ROOM} edits the owner's own line: the same words, and the line reads as written",
    "updateOrganization": f"{_TIER3}; the route's own door (an agent only tightens a spend limit) is held by "
                          "tests/test_agent_limits_tighten_v0674_db.py",
    "grantSupportReview": f"{_TIER3}; the route's own door ('a person grants review access, not an agent') is held by "
                          "tests/test_chat_support_review_agent_91mt.py",
    "revokeSupportReview": f"{_TIER3}; the route's own door, the grant's words, is held by "
                           "tests/test_chat_support_review_agent_91mt.py",
    "placeFundsHold": _FUNDS_HOLD,
    "renewFundsHold": _FUNDS_HOLD,
    "releaseFundsHold": _FUNDS_HOLD,
    "escalateFundsHold": _FUNDS_HOLD,
}
