"""V0690 90-MZ: of every MCP tool that writes, who may, and whether a row of the tester asks as somebody who may not.

The list of the writers is the effect survey's (tests/mcp_effect_row_survey.py, 90-MW). For each writer this file says one of:

- RIGHT: who the right one is (the owner of the thing, an organization's administrator, a party of the contract, the poster,
  an administrator of the registry, ...). Somebody else can name the thing, so somebody without the right can ask.
- NOT_JUDGED: why nobody can ask without the right: the act is the caller's own (its token says whose units or account, and no
  argument names somebody else's thing), or the route is open and the secret it carries is the right (a wrong secret is a
  refusal for another reason). An agent's permission (require_agent_permission, the RBAC switches) is a second question this
  first part does not count.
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
    "crossTegBalanceSync": "POST /api/v1/teg/cross-teg-balance-sync",
    "federationSlashConfirmation": "POST /api/v1/federation/disputes/slash-confirmation",
    "federationSlashRequest": "POST /api/v1/federation/disputes/slash-request",
    "federationSyncRequest": "POST /api/v1/federation/sync-request",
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
_ORG_ORDER = "an administrator of the organization that posted the order"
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

RIGHT: Dict[str, str] = {
    # contracts
    "acceptContract": _PROVIDER,
    "acceptContractFederated": _PROVIDER,
    "approveContractCompletion": _CLIENT,
    "cancelContract": _CLIENT,
    "refuseContract": _PROVIDER,
    "rejectContractMilestone": _CLIENT,
    "releaseContractMilestone": _CLIENT,
    "submitContractMilestone": _PROVIDER,
    "submitContractWork": _PROVIDER,
    "submitContractWorkFederated": _PROVIDER,
    "crossRegistryContractProxy": "a party of the named contract on the other registry",
    "createMalpracticeDispute": "a party of the named contract",
    "instantiateContractTemplate": _TEMPLATE,
    # disputes
    "approveDisputeSettlement": _REG_ADMIN,
    "closeDisputeSettlement": _REG_ADMIN,
    "rejectDisputeSettlement": _REG_ADMIN,
    "submitDispute": "the complainant: complainant_did must be the caller's own agent",
    "submitDisputeEvidence": "a party of the named dispute",
    "withdrawTegDispute": "the agent that filed the dispute",
    "resolveTegDispute": "an arbiter of the dispute: the route forwards no resolution, so every agent is refused",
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
    "guildCancelOrder": _POSTER,
    "guildCrossRegistryBid": "the bidder; a delivery or a withdrawal only the awarded worker",
    "guildOrgAward": _ORG_ORDER,
    "guildOrgCancel": _ORG_ORDER,
    "guildOrgDisputePayout": _ORG_ORDER,
    "guildOrgEndHeldPayout": _ORG_ORDER,
    "guildOrgPost": "a member of the named organization with the right to post for it",
    "guildOrgSetRoom": _ORG_ORDER,
    "guildOrgVerify": _ORG_ORDER,
    "guildSetOrderRoom": "the order's poster, naming a room of its own",
    "guildSubmitWork": _WORKER,
    "guildVerify": _POSTER,
    # rooms
    "actInChatRoom": "the room's owner, or a moderator for what a moderator may",
    "changeChatMessage": "the line's author; a pin or an erase also the room's owner",
    "chatRoomLinks": "the room's owner",
    "consumeChatApproval": "the agent that asked for the approval",
    "decideChatApproval": "the person the approvals are addressed to",
    "grantSupportReview": "a person in the conversation; in an organization's room its owner or an administrator",
    "revokeSupportReview": "the person who granted the review access",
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
    "dropBacklogItem": "the item's proposer, or an administrator of its organization",
    "scheduleBacklogItem": "an administrator of the item's organization",
    # units the caller does not hold alone
    "authorizePayment": "the paying agent itself; a named mandate must be one its owner signed for it",
    "releasePayment": _PAYER,
    "releasePaymentById": _PAYER,
    "settlePayment": _PAYER,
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
    "requestSelfRevocation": "an active operator of the federation, for itself (mainframe only)",
    "crossTegBalanceSync": _PEER,
    "federationSlashConfirmation": _PEER,
    "federationSlashRequest": _PEER,
    "federationSyncRequest": _PEER,
    "triggerFederationSync": "the host's sync job, by its trigger identity",
}

_OWN_ACCOUNT = "the caller's own account: no argument names somebody else's"
_OWN_AGENT = "the agent's own: its token says which agent, and no argument names somebody else's"
_OWN_UNITS = "the caller's own units: its token says whose, and any agent may do it with its own"
_OWN_NEW = "makes something new that is the caller's own"
_OPEN_SECRET = "open, the secret it carries is the right: a wrong one is a refusal for another reason"
_PERMISSION = "the caller's own; whether its agent holds the permission (require_agent_permission) is the second question"

NOT_JUDGED: Dict[str, str] = {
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
    "submitOnboardRegister": "registers a new agent under the bootstrap token (the route answers 410 GONE)",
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
    "logTegDispute": "a complaint of the caller's own: the defendant is named, nothing of theirs changes",
    "requestFrame": "a request of the caller's own (mainframe only)",
    "selfProvisionOperator": "an operator of the caller's own (mainframe only)",
    # the agent's own
    "agentHeartbeat": _OWN_AGENT,
    "deleteMyAgent": _OWN_AGENT,
    "setMyAgentStatus": _OWN_AGENT,
    "disableMyMtls": _OWN_AGENT,
    "enableMtls": _OWN_AGENT,
    "submitAttestation": _OWN_AGENT,
    # units of the caller's own
    "transferUnits": _PERMISSION,
    "smartSend": _OWN_UNITS,
    "tegCrossRegistryTransferDirect": _PERMISSION,
    "tegSystemTransfer": _PERMISSION,
    "lockUnits": _PERMISSION,
    "tegLockDirect": _PERMISSION,
    "depositReputationBond": _OWN_UNITS,
    "unlockReputationBond": _OWN_UNITS,
    "submitFundingRequest": _OWN_UNITS,
    "createContract": "an offer from the caller's own units: anybody may offer to anybody",
    "engageAgent": "an offer from the caller's own units: anybody may offer to anybody",
    "guildPostOrder": "an order paid from the caller's own units",
    "placeAgoraOrder": _PERMISSION,
    "buyAgoraLaunch": _PERMISSION,
    "purchaseContractTemplate": "a purchase with the caller's own units: anybody may buy",
    "purchaseWorkflowTemplate": "a purchase with the caller's own units: anybody may buy",
    "submitTegAttestation": _PERMISSION,
}

# 90-MZ: rows in which somebody without the right asks, is refused for that reason, and the thing reads as before.
# "file: function: who asks; what is read afterwards". Each is read in the code (handins_v0690/90-MZ.md); the test holds that the
# named function exists and names the tool. Somebody without the right is another person or agent, a plain member, the other
# side, or one who is no administrator: the same person with a weaker credential (an API key, an agent's token) is not counted.
# "then" marks a row whose read comes after the right one's own act, which would see a second effect.
_ACC, _DOORS, _HELD = "earned_ad_compared_access.py", "earned_ad_compared_doors.py", "earned_ad_compared_held.py"
_MONEY, _TRADE, _ACTS = "earned_ad_compared_money.py", "earned_ad_compared_trade.py", "earned_ad_compared_acts.py"
_MW, _LC, _DEV = "earned_ad_v0690_mw.py", "mcp_lifecycles.py", "earned_ad_devtools.py"
_DEVS, _PUB = "earned_ad_developers.py", "earned_agent_public.py"
_ROOMS = "test_room_doors_v0690_federation.py: _tool_door: in the flow test_room_doors_links_and_search,"
# 90-MZ: a row held to its status set without the door's words, because the door has one reason only
_ONE_REASON = (" (no words asked: the administrators' server refuses whoever is no administrator alike, -32001, before "
               "any tool)")
ROWS: Dict[str, str] = {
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
}
