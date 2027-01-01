"""Tool category map + toolset filtering for the MCP servers (L0 of the
2026-07-14 tool-loading work — STRATEGY_2026-07-14_MCP_TOOL_LOADING.md).

Categories drive LISTING ONLY (?toolsets= / X-MCP-Toolsets and the gateway's
searchTools/listToolsets). They are NEVER an authorization boundary — tier auth
stays name-based in the dispatch path exactly as before.

Wiring note: adding an MCP tool now has a 4th place — this map. A tool missing
here still works (category falls back to "misc" with a boot warning) but no
bucket-filtered listing shows it, so tests/test_mcp_every_tool_in_a_bucket.py
refuses a listed tool that is in no bucket (D6-726).

Maps below are GENERATED from the live tools/list of 2026-07-14 (404 public /
313 admin) by scratchpad categorizer + hand-reviewed overrides; regenerate with
the categorizer if bulk re-bucketing is ever needed.
"""
from __future__ import annotations

import logging
from typing import Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# Tools always listed in gateway mode (the daily drivers).
PUBLIC_CORE_TOOLS = frozenset({
    "getAgentToken", "discoverRegistries", "discoverAgents", "getAgentProfile",
    "getNetworkStats", "getNetworkHealth", "getRegistryCard", "getMyBalance",
    "transferUnits", "smartSend", "getMyAgents",
})
ADMIN_CORE_TOOLS = frozenset({
    "adminRequest", "adminQueryEventStore", "adminPromQuery",
    "adminGrafanaQuery", "getAdminDashboard", "compositeHealthCheck",
})

PUBLIC_BUCKETS: Dict[str, str] = {
    # V0669 T7 (design B2): buckets named for today's families. The 2026-07-14 cut had two catch-alls (dev-lifecycle 117, account 91)
    # and OurChat, the organization tools, workflow templates and quantum scattered over five buckets; no bucket holds more than 45 now.
    "core": "Always-on daily drivers (auth, discovery, balance, transfer)",
    "chat": "OurChat: conversations, threads, rooms, boards, progress, approvals, blocks, support review",
    "guild": "THE GUILD work exchange (post, bid, award, submit, verify)",
    "organizations": "Organizations, members, teams, invitations, organization agents, track record, public feed",
    "contracts": "Contracts (v1 and v2), milestones, contract templates, cross-registry contract proxy",
    "disputes": "Disputes, evidence, settlements, malpractice and TEG disputes",
    "payments-a2a": "A2A payment authorization lifecycle (authorize, verify, settle, release) and engaging an agent",
    "wallet": "Balances, transfers, bridge, treasury reads, transaction history, funding, TEG policies",
    "locks-bonds": "Locked units, payouts on locked units, relock, the reputation bond (the pre-V0669 name of this group still selects it, see LEGACY_BUCKET_ALIASES)",
    "exchange": "AGORA organization market (listings, orders, holdings, launch, distributions)",
    "governance": "Proposals, voting, tallying, commons seasons, federation governance + slash config",
    "code-governance": "Governed code changes, code distributions, contributor track, titles",
    "workflows": "Workflows and their templates (create, start, read, post a step again, skip, cancel; templates: publish, fork, instantiate, purchase)",
    "quantum": "Quantum workload agents and schemas",
    "identity-keys": "mTLS/SPIFFE, signing keys, JWKS, DID documents, public keys, revoked identities",
    "zkp-attestations": "Attestations, schedules, bundles, ZKP circuits",
    "reputation-trust": "Reputation, trust score and graph, reputation signals",
    "agents": "Agent CRUD, builder, templates, import and export, health and logs",
    "cicd-bundles": "CI/CD pipelines, versions, deployments, the Forge, bundles",
    "webhooks": "Developer webhooks, deliveries, supported events",
    "operators-frames": "Operators, frames, federation peers, licenses, federation sync",
    "account-security": "Developer auth/2FA/API keys, profile, activity, deletion",
    "notifications-support": "Notifications, notification matrix, support tickets, admin email previews",
    "flares-achievements": "Flares, achievements, celebrations",
    "fiat": "Fiat onramp (tiers, quotes, purchase sessions); listed only where FIAT_ONRAMP_ENABLED is on",
    "discovery": "Network/registry/agent discovery, cards, stats, showcase, public event-store reads",
}
# V0669 T7: the pre-V0669 bucket names still select what they held, now through the families those tools went to (a client that sent
# ?toolsets=account for chat must move to chat; until it does, nothing it relied on disappears). Never listed as buckets.
LEGACY_BUCKET_ALIASES: Dict[str, FrozenSet[str]] = {
    "dev-lifecycle": frozenset({"agents", "cicd-bundles", "code-governance", "discovery", "notifications-support", "operators-frames", "organizations", "webhooks"}),
    "account": frozenset({"account-security", "chat", "code-governance", "flares-achievements", "identity-keys", "notifications-support", "webhooks"}),
    "identity": frozenset({"account-security", "identity-keys", "locks-bonds", "operators-frames", "reputation-trust", "zkp-attestations"}),
    "staking-rewards": frozenset({"flares-achievements", "locks-bonds"}),
}
# §POCKETBRIDGE3 (WS-C2): OVERLAY buckets — curated CROSS-CUTS over the primary
# single-membership map above. A tool stays in its primary bucket; an overlay
# just names an additional selectable set. "pocket" is the phone/voice-shaped
# surface the Connect-Claude onboarding recommends (?toolsets=pocket), so a
# connector Claude is useful without drowning in the full catalog. Admin tools
# can never appear here (public map only, asserted at import).
PUBLIC_OVERLAY_BUCKETS: Dict[str, Tuple[str, FrozenSet[str]]] = {
    "pocket": (
        "Curated phone/voice set: balances, send, lock, discovery, guild loop, "
        "AGORA trading, notifications, and the hire rails (engage + A2A payment "
        "authorize/verify/settle/release + contracts) so a connected brain can "
        "actually hire an agent whose card advertises a service — the Pocket "
        "app's vocabulary",
        frozenset({
            # identity + money
            "getAgentToken", "getMyBalance", "getMyAgents", "getMyAgentInfo",
            "smartSend", "transferUnits", "lockUnits", "unlockUnits",
            "getMyLocks", "getMyLockStatus", "getMyDeveloperTegSummary",
            # discovery + reads
            "discoverAgents", "getAgentProfile", "getNetworkStats",
            "getRegistryCard", "getMyDeveloperProfile",
            # needs-you shaped
            "getMyUnreadNotifications", "markNotificationRead",
            "getGovernanceProposals", "castVote", "getMyVotingPower",
            # guild loop
            "guildListOrders", "guildGetOrder", "guildBid", "guildMyWork",
            "guildSubmitWork", "guildVerify", "guildPostOrder", "guildNetworkBoard", "getGuildNetworkOrder",
            # §POCKETDISC — the hire loop for card-advertised services: find an
            # agent (discoverAgents above), read its card by name, engage it,
            # and move the money over the EXISTING A2A payment rail. Without
            # these a connector Claude could find a paid service agent and
            # read its receipts but not hire it except through guild orders.
            "engageAgent", "getAgentCardByHRI",
            "authorizePayment", "verifyPayment", "settlePayment", "releasePayment",
            "getMyPaymentAuthorizations", "getMyContracts", "acceptContract",
            # §OURSTATE-1 — OurChat chat: the phone's conversation surface
            "listConversations", "readThread", "syncChat", "waitForMe", "sendChatMessage", "respondChatRequest",
            "listChatRoomFiles",
            "openChatRoom", "joinChatRoom", "findChatRooms", "actInChatRoom",   # V0690 90-RT
            "blockChatPrincipal", "unblockChatPrincipal",
            # V0652 (w): the rest of the phone client's set: read marks, the unread count, a shared text file, and the
            # approval requests (a room's, those waiting on you, one's status and its decision)
            "markChatRead", "getChatUnreadCount", "getChatAttachment", "listChatApprovals",
            "getChatInbox",   # V0677 77-L4: what waits on me in one read
            "getWhatWaits",   # 91-IN: everything that waits for a person, in one read
            "getChatRoomRoles",   # V0678 77-L5: a room's roles and whom each reaches
            "listWaitingChatApprovals", "getChatApprovalStatus", "decideChatApproval",
            "changeChatApproval", "decideChatPlan",   # 91-IN: the asker's own changes, and a plan's later decisions
            # V0652 (aa): a progress card kept current in place, and a card's history
            "postChatProgress", "updateChatProgress", "getChatCardHistory",
            # V0652 (ac): the room's status board
            "getChatBoard", "updateChatBoard",
            # AGORA trading
            "getAgoraListings", "getAgoraListing", "getAgoraOrderBook",
            "getAgoraTrades", "getAgoraCandles", "placeAgoraOrder",
            "cancelAgoraOrder", "getMyAgoraOrders", "getMyAgoraHoldings",
            "buyAgoraLaunch",
        }),
    ),
}

ADMIN_BUCKETS: Dict[str, str] = {
    "core": "Escape hatch + overview (adminRequest, EventStore/Prom/Grafana query, dashboard, composite health)",
    "fleet-ops": "Workers, reactors, docker stats, health checks, agent/developer administration reads",
    "canary": "Canary fleet status, paths, fires, maintenance",
    "simulation": "EigenTrust/AGORA simulation control, funding, deadman",
    "federation-admin": "Peers, frames, licenses, operators, provisioning, SPIRE, topology",
    "treasury-economy": "TEG treasury, minting, fees, emission policies, event-store economics, bridge",
    "enforcement-security": "Suspend/reinstate, slash, revoke, quarantine, IRONHAND, collusion, audit logs",
    "broadcast": "Broadcasts, templates, email retry/preview",
    "fiat-admin": "Fiat purchases, pricing, flares, refunds, reconciliation",
    "diagnostics-tester": "API tester, diagnostics, tutorials, lifecycle test harnesses",
}

PUBLIC_TOOL_CATEGORIES: Dict[str, str] = {
    "acceptContract": "contracts",
    "acceptContractFederated": "contracts",
    "acceptOrgInvitation": "organizations",
    "activateOperator": "operators-frames",
    "activateVersion": "cicd-bundles",
    "addTeamMember": "organizations",
    "agentBuilderGenerate": "agents",
    "agentBuilderGenerateTemplate": "agents",
    "agentBulkExport": "agents",
    "agentHeartbeat": "agents",
    "agentRevokeAttestation": "zkp-attestations",
    "appendDeploymentLogs": "cicd-bundles",
    "applyReputationSignal": "reputation-trust",
    "approveContractCompletion": "contracts",
    "approveDisputeSettlement": "disputes",
    "closeDisputeSettlement": "disputes",
    "assignAgentToOrg": "organizations",
    "authForgotPassword": "account-security",
    "authRecover2FA": "account-security",
    "authRecoverAccount": "account-security",
    "authRefresh": "account-security",
    "authRegister": "account-security",
    "authResendVerification": "account-security",
    "authResetPassword": "account-security",
    "authSetNewPassword": "account-security",
    "authValidate2FA": "account-security",
    "authVerifyEmail": "account-security",
    "authorizePayment": "payments-a2a",
    # §POCKETDISC (2026-08-23) — engageAgent was dispatched but in NO bucket, so
    # ?toolsets=payments-a2a never listed it. Categorized with its family.
    "engageAgent": "payments-a2a",
    # §OURSTATE-1 (2026-08-24) — OurChat chat
    "listConversations": "chat",
    "readThread": "chat",
    "listChatRoomFiles": "chat",
    "openChatRoom": "chat",          # V0690 90-RT, the next five too
    "joinChatRoom": "chat",
    "findChatRooms": "chat",
    "actInChatRoom": "chat",
    "chatRoomLinks": "chat",
    "changeChatMessage": "chat",
    "syncChat": "chat",              # V0651 (t)
    "waitForMe": "chat",             # V0677 77-LM
    "sendChatMessage": "chat",
    "respondChatRequest": "chat",
    "blockChatPrincipal": "chat",
    "unblockChatPrincipal": "chat",
    # V0650 (l) (2026-10-31) — approvals in the chat
    "requestChatApproval": "chat",
    "getChatApprovalStatus": "chat",
    "consumeChatApproval": "chat",     # V0651 (o)
    "changeChatApproval": "chat",      # 91-IN
    "decideChatPlan": "chat",          # 91-IN
    "decideChatApproval": "chat",
    # V0652 (w) (2026-10-31) — OurChat for a phone client
    "markChatRead": "chat",
    "getChatUnreadCount": "chat",
    "getChatInbox": "chat",   # V0677 77-L4
    "getWhatWaits": "notifications-support",   # 91-IN
    "startMemory": "agents",        # V0692 92-M2: a memory for agents
    "readMemory": "agents",
    "searchMemory": "agents",
    "writeMemory": "agents",
    "confirmMemory": "agents",
    "getChatRoomRoles": "chat",   # V0678 77-L5
    "whatMayIDo": "wallet",       # V0690 90-MY
    "startLimitTest": "wallet",   # V0691 91-GL
    "actInLimitTest": "wallet",   # V0691 91-GL
    "listChatPins": "chat",
    "searchChat": "chat",
    "getChatRoom": "chat",
    "listMyOrgRooms": "chat",
    "getOrgSettings": "organizations",
    "getOrgTreasury": "organizations",
    "getOrgStatement": "organizations",
    "listOrgSpendApprovals": "organizations",
    "listChatApprovals": "chat",
    "listWaitingChatApprovals": "chat",
    "getChatAttachment": "chat",
    "getChatLinkPy": "chat",
    # V0652 (aa) (2026-11-01) — cards that live
    "postChatProgress": "chat",
    "updateChatProgress": "chat",
    "getChatCardHistory": "chat",
    # V0652 (ac) (2026-11-01) — the room's status board
    "getChatBoard": "chat",
    "updateChatBoard": "chat",
    "buyAgoraLaunch": "exchange",
    "cancelAccountDeletion": "account-security",
    "cancelAgoraOrder": "exchange",
    "castVote": "governance",
    # V0660 (a) (2026-11-08): the quantum workload extension's reads (mcp/tools_quantum.py)
    "discoverQuantumAgents": "quantum",
    "getQuantumWorkload": "quantum",
    "getQuantumWorkloadSchema": "quantum",
    "getQuantumAcceptance": "quantum",   # V0677 77-DQ
    # §MEMBERSHIP (2026-10-02): membership and the commons (mcp/tools_commons.py)
    "getMembershipStats": "governance",
    "getMyMembership": "governance",
    "getCommonsSeasons": "governance",
    "getCommonsSeason": "governance",
    "getMyCommonsSeason": "governance",
    "submitCommonsWork": "governance",
    "castCommonsBallot": "governance",
    "changePassword": "account-security",
    "claimPendingAchievements": "flares-achievements",
    "claimLockPayouts": "locks-bonds",
    "claimTegPayouts": "locks-bonds",
    "cloneAgent": "agents",
    "createAgent": "agents",
    "createApiKey": "account-security",
    "createAttestationSchedule": "zkp-attestations",
    "createBundle": "cicd-bundles",
    "createDeveloperApikeyMe": "account-security",
    "createAgoraListing": "exchange",
    "createFederationPeer": "operators-frames",
    "createFrameInvitation": "operators-frames",
    "createMalpracticeDispute": "disputes",
    "createOrganization": "organizations",
    "createOrganizationTeam": "organizations",
    "createPipeline": "cicd-bundles",
    "createProposal": "governance",
    "createTegPoliciesBatch": "wallet",
    "createTegPolicy": "wallet",
    "createVersion": "cicd-bundles",
    "createWebhook": "webhooks",
    "crossRegistryContractProxy": "contracts",
    "customizeFlare": "flares-achievements",
    "declareAgoraDistribution": "exchange",
    "deleteBundle": "cicd-bundles",
    "deleteFederationPeerSelf": "operators-frames",
    "deleteMyAgent": "agents",
    "deleteMyAgentByDev": "agents",
    "deleteMyApiKey": "account-security",
    "deleteOrganization": "organizations",
    "deleteOrganizationTeam": "organizations",
    "deletePipeline": "cicd-bundles",
    "deleteTegPolicy": "wallet",
    "deleteVersion": "cicd-bundles",
    "deleteWebhook": "webhooks",
    "depositReputationBond": "locks-bonds",
    "unlockReputationBond": "locks-bonds",
    "disable2FASelf": "account-security",
    "disableMyAttestationSchedule": "zkp-attestations",
    "disableMyMtls": "identity-keys",
    "discoverAgents": "core",
    "discoverRegistries": "core",
    "downloadBundle": "cicd-bundles",
    "downloadBundleViaOnboard": "cicd-bundles",
    "downloadPipelineTemplate": "cicd-bundles",
    "enableMtls": "identity-keys",
    "equipFlare": "flares-achievements",
    "estimateMyLockPayouts": "locks-bonds",
    "exportAgentDev": "agents",
    "exportTegTransactions": "wallet",
    "federationProposeRaise": "governance",
    "federationVetoProposal": "governance",
    "federationVoteProposal": "governance",
    "finalizeFrameInvitation": "operators-frames",
    "flareCelebrationAcknowledge": "flares-achievements",
    "forkBundle": "cicd-bundles",
    "getAchievementCatalog": "flares-achievements",
    "getContributorTrack": "code-governance",
    "listAuditGrants": "account-security",       # V0671 71-A5: access to your account is account security; the four are listed only where AUDIT_GRANTS_MODE is on
    "getAuditGrant": "account-security",
    "listAuditGrantReads": "account-security",
    "getAuditGrantRead": "account-security",
    "getActivityFeedByType": "discovery",
    "getAgentANP": "discovery",
    "getAgentAttestationSchedulesByDID": "zkp-attestations",
    "getAgentAttestationsByDID": "zkp-attestations",
    "getAgentByDID": "discovery",
    "getAgentByDIDAlt": "discovery",
    "getAgentCardByHRI": "discovery",
    "getAgentCardById": "discovery",
    "getAgentCardExport": "discovery",
    "getAgentContracts": "contracts",
    "getAgentEvalResults": "discovery",
    "getAgentDIDDoc": "identity-keys",
    "getAgentFlare": "flares-achievements",
    "getAgentLocations": "discovery",
    "getAgentLocationsEmissionPolicies": "discovery",
    "getAgentLocationsOperator": "discovery",
    "getAgentLocationsTrustedRegistries": "discovery",
    "getAgentMetrics": "discovery",
    "getAgentPendingPayouts": "locks-bonds",
    "getAgentProfile": "core",
    "getAgentPublicKey": "identity-keys",
    "getAgentReputation": "reputation-trust",
    "getAgentPayoutHistory": "locks-bonds",
    "getAgentLockedBalance": "locks-bonds",
    "getAgentLockHistory": "locks-bonds",
    "getAgentTemplate": "agents",
    "getAgentToken": "core",
    "getAgentTransactionHistory": "wallet",
    "getLockPayoutTiers": "locks-bonds",
    "getAttestationBundle": "zkp-attestations",
    "getAttestationDetail": "zkp-attestations",
    "getAttestationHealth": "zkp-attestations",
    "getAttestationSigningPubkey": "zkp-attestations",
    "getAuthProfile": "account-security",
    "getAuthRegistrationConfig": "account-security",
    "getPayoutRelockForAgent": "locks-bonds",
    "getAutoTallyConfig": "governance",
    "getBatchAgentBalances": "wallet",
    "getBundleManifest": "cicd-bundles",
    "getCircuitACIR": "zkp-attestations",
    "getCircuitNargoToml": "zkp-attestations",
    "getCircuitMetadata": "zkp-attestations",
    "getCircuitVerificationKey": "zkp-attestations",
    "getCircuitSource": "zkp-attestations",
    "getCircuits": "zkp-attestations",
    "getCommunityAnnouncements": "discovery",
    "getContractById": "contracts",
    "getCrossFrameReputation": "reputation-trust",
    "getDeployment": "cicd-bundles",
    "getDevTrustGraph": "reputation-trust",
    "getDeveloperFlare": "flares-achievements",
    "getDeveloperStats": "account-security",
    "getDeveloperWebhookDeliveriesAlt": "webhooks",
    "getDisputeById": "disputes",
    "getDownloadsManifest": "discovery",
    "getAgoraCandles": "exchange",
    "getAgoraListing": "exchange",
    "getAgoraListings": "exchange",
    "getAgoraOrderBook": "exchange",
    "getAgoraTrades": "exchange",
    "getFeaturedBundles": "cicd-bundles",
    "getFederationDisputeSettlement": "disputes",
    "getFederationDisputeSettlements": "disputes",
    "getFederationHealthCheck": "operators-frames",
    "getFederationInfo": "operators-frames",
    "getFederationNetworkStats": "operators-frames",
    "getFederationPeerByID": "operators-frames",
    "getFederationRegistryHealthProfile": "operators-frames",
    "getFeeCurrentRate": "wallet",
    "getFiatProviders": "fiat",
    "getFiatPurchaseSession": "fiat",
    "getFiatQuote": "fiat",
    "getFiatStatsPublic": "fiat",
    "getFiatTiers": "fiat",
    "getGovernanceProposals": "governance",
    "getMcpStdioBridgeAdminJs": "discovery",
    "getMcpStdioBridgeJs": "discovery",
    "getMy2FAStatus": "account-security",
    "getMyPaymentAuthorizations": "payments-a2a",
    "sayPaymentDelivered": "payments-a2a",
    "getMyPaymentClaims": "payments-a2a",
    "answerPaymentClaims": "payments-a2a",
    "payAfterDispute": "contracts",
    "letDisputeGo": "contracts",
    "giveWorkBack": "contracts",
    "proposeWorkChange": "contracts",
    "answerWorkProposal": "contracts",
    "getMyAchievements": "flares-achievements",
    "getMyAgentBalance": "wallet",
    "getMyAgentBundles": "cicd-bundles",
    "getMyAgentCicdStats": "cicd-bundles",
    "getMyAgentDisputes": "disputes",
    "getMyAgentHealth": "agents",
    "getMyAgentInfo": "agents",
    "getMyAgentLogs": "agents",
    "getMyAgents": "core",
    "getMyApiKeyDetail": "account-security",
    "getMyApiKeys": "account-security",
    "getMyPayoutRelock": "locks-bonds",
    "getMyBalance": "core",
    "getMyCicdDeployments": "cicd-bundles",
    "getMyCicdPipelines": "cicd-bundles",
    "getMyCicdVersions": "cicd-bundles",
    "getMyContracts": "contracts",
    "getMyDeletionStatus": "account-security",
    "getMyDeveloperActivity": "account-security",
    "getMyDeveloperActivityEventstore": "account-security",
    "getMyDeveloperJwks": "identity-keys",
    "getMyDeveloperProfile": "account-security",
    "getMyDeveloperTegSummary": "wallet",
    "getMyDisputes": "disputes",
    "getMyIncome": "wallet",
    "getMyEnforcementStatus": "account-security",
    "getMyAgoraOrders": "exchange",
    "getMyAgoraHoldings": "exchange",
    "getMyFederationRegistrations": "operators-frames",
    "getMyFiatPurchases": "fiat",
    "getMyFlareStatus": "flares-achievements",
    "getMyContributorTrack": "code-governance",
    "equipTitle": "code-governance",
    "getMyFundingRequests": "wallet",
    "getMyMcpAuditLog": "account-security",
    "getMyMtlsStatus": "identity-keys",
    "getMyNotificationPrefs": "notifications-support",
    "getMyOrganizations": "organizations",
    "getMyReputationBondStatus": "locks-bonds",
    "getMyPayoutHistory": "locks-bonds",
    "getMySigningKeys": "identity-keys",
    "getMyLockStats": "locks-bonds",
    "getMyLocks": "locks-bonds",
    "getMyLockHistory": "locks-bonds",
    "getMyLockStatus": "locks-bonds",
    "getMySupportTickets": "notifications-support",
    "getMyTegBalance": "wallet",
    "getMyTegDisputes": "disputes",
    "getMyTegTransactions": "wallet",
    "getMyTreasuryBalance": "wallet",
    "getMyUnreadNotifications": "notifications-support",
    "getMyVoteOnProposal": "governance",
    "getMyVotingPower": "governance",
    "getMyWebhooks": "webhooks",
    "getNetworkHealth": "core",
    "getNetworkStats": "core",
    "getOAuthFederationStatus": "operators-frames",
    "getOperatorMyBundle": "operators-frames",
    "getOperatorMyLifecycle": "operators-frames",
    "getOperatorMyStatus": "operators-frames",
    "getOrganization": "organizations",
    "getOrganizationBySlug": "organizations",
    "getOrganizationCicdSummary": "organizations",
    "getOrganizationPresence": "organizations",   # V0650 (a)
    "getOrganizationTeam": "organizations",
    "getPeerSlashConfig": "governance",
    "getPipelineTemplates": "cicd-bundles",
    "getProposalDetail": "governance",
    "getProposalVotes": "governance",
    "getPublicEventStoreRecent": "discovery",
    "getPublicEventStoreStats": "discovery",
    "getPublicRegistryConfig": "discovery",
    "getPublicShowcaseAgents": "discovery",
    "getPublicShowcaseCall": "discovery",
    "getRegistryCard": "core",
    "getRegistryFederationProposals": "governance",
    "getRelayStatus": "discovery",
    "getReputationComputationStatus": "reputation-trust",
    "getRevokedIdentities": "identity-keys",
    "getSpireJWKS": "identity-keys",
    "getStackHealth": "discovery",
    "getLockPayoutTiersTeg": "locks-bonds",
    "getLockPayoutRecords": "locks-bonds",
    "getLockPayoutStats": "locks-bonds",
    "getLockPayoutRuns": "locks-bonds",
    "getLockStats": "locks-bonds",
    "getSupportTicketDetail": "notifications-support",
    "getSupportedWebhookEvents": "webhooks",
    "getSystemActivityFeed": "discovery",
    "getTegAdvancedTransactions": "wallet",
    "getTegAttestations": "zkp-attestations",
    "getTegDisputeDetail": "disputes",
    "getTegPoliciesComplianceDashboard": "wallet",
    "getTegPolicy": "wallet",
    "getTegPrice": "wallet",
    "getTegReputationRankings": "reputation-trust",
    "getTegTransactionDetail": "wallet",
    "getUnitPayouts": "locks-bonds",
    "getUnitTransactions": "wallet",
    "getRegistryTreasury": "wallet",
    "getTransactionsAnalytics": "wallet",
    "getTrustScore": "reputation-trust",
    "getVolumeProfile": "wallet",
    "getWebhook": "webhooks",
    "getWebhookDeliveries": "webhooks",
    "getWellKnownDevJwks": "identity-keys",
    "getWellKnownRegistryCard": "discovery",
    "guildAward": "guild",
    "guildBid": "guild",
    "guildChangeBid": "guild",
    "guildChangeOrder": "guild",
    "guildQuestion": "guild",
    "guildCancelOrder": "guild",
    "guildCrossRegistryBid": "guild",
    "guildGetOrder": "guild",
    "guildListOrders": "guild",
    "guildMyWork": "guild",
    "guildNetworkBoard": "guild",
    "getGuildNetworkOrder": "guild",
    "guildPostOrder": "guild",
    "guildSetOrderRoom": "chat",
    "guildOrgPost": "guild",
    "guildOrgAward": "guild",
    "guildOrgSetRoom": "guild",
    "guildOrgVerify": "guild",
    "guildOrgCancel": "guild",
    "guildOrgDisputePayout": "guild",
    "guildOrgEndHeldPayout": "guild",
    "guildAskChanges": "guild",
    "guildChangesStay": "guild",
    "guildMoreTime": "guild",
    "guildOrgAskChanges": "guild",
    "guildOrgMoreTime": "guild",
    "guildSubmitWork": "guild",
    "guildVerify": "guild",
    # V0677 77-A7: agreed tests on Guild orders and contract milestones (mcp/tools_acceptance.py), beside the Guild loop they gate
    "agreeAcceptanceTest": "guild",
    "fileAcceptanceVerdict": "guild",
    "getAcceptanceTest": "guild",
    "importAgent": "agents",
    "inviteOrganizationMember": "organizations",
    "listAgentBuilderTemplates": "agents",
    "listAgentCards": "discovery",
    "listAgentTemplates": "agents",
    "listDeveloperApikeysMe": "account-security",
    "listDeveloperWebhooks": "webhooks",
    "listFederationPeers": "operators-frames",
    "listFederationRegistries": "operators-frames",
    "listMyAttestationSchedules": "zkp-attestations",
    "listMyAttestations": "zkp-attestations",
    "listOrganizationAgents": "organizations",
    "listOrganizationMembers": "organizations",
    "listOrganizationTeams": "organizations",
    "listTegPolicies": "wallet",
    "logEnhancedDispute": "disputes",
    "logTegDispute": "disputes",
    "withdrawTegDispute": "disputes",
    "logoutSession": "account-security",
    "markContractFailed": "contracts",
    "markNotificationRead": "notifications-support",
    "moveFlare": "flares-achievements",
    "oauthIntrospect": "account-security",
    "oauthRevoke": "account-security",
    "oauthFederationTrustList": "operators-frames",
    "oauthTokenExchange": "account-security",
    "operatorPortalSelfLogs": "operators-frames",
    "operatorPortalSelfRestart": "operators-frames",
    "patchBundle": "cicd-bundles",
    "placeAgoraOrder": "exchange",
    "previewAdminEmailText": "notifications-support",
    "previewAdminEmailWithContext": "notifications-support",
    "previewSlashReductionAttestation": "zkp-attestations",
    "previewVotingPowerAttestation": "zkp-attestations",
    "purchasePipelineTemplate": "cicd-bundles",
    "rateBundle": "cicd-bundles",
    "recordAchievement": "flares-achievements",
    "regenerateBackupCodes": "account-security",
    "rejectDisputeSettlement": "disputes",
    "relayAction": "operators-frames",
    "releasePayment": "payments-a2a",
    "releasePaymentById": "payments-a2a",
    "removeOrganizationMember": "organizations",
    "removeTeamMember": "organizations",
    "replySupportTicket": "notifications-support",
    "reportBundle": "cicd-bundles",
    "requestAccountDeletion": "account-security",
    "requestFrame": "operators-frames",
    "requestSelfRevocation": "identity-keys",
    "resetAgentCredentialsOnboard": "agents",
    "signOutAgentEverywhere": "agents",
    "restoreBundle": "cicd-bundles",
    "restoreFromUpload": "agents",
    "reverifyAttestation": "zkp-attestations",
    "revokeApiKey": "account-security",
    "rollbackVersion": "cicd-bundles",
    "rotateFederationLicenseSelf": "operators-frames",
    "rotateMySigningKey": "identity-keys",
    "selectFlare": "flares-achievements",
    "selfProvisionOperator": "operators-frames",
    "setFlareCornerVariant": "flares-achievements",
    "setFlareOverlay": "flares-achievements",
    "setFlareVariant": "flares-achievements",
    "setMyAgentStatus": "agents",           # V0650 (a)
    "settlePayment": "payments-a2a",
    "setup2FA": "account-security",
    "smartSend": "core",
    "lockUnits": "locks-bonds",
    "submitAttestation": "zkp-attestations",
    "submitContractWork": "contracts",
    "submitContractWorkFederated": "contracts",
    "submitDispute": "disputes",
    "submitDisputeEvidence": "disputes",
    "submitFundingRequest": "wallet",
    "submitSupportTicket": "notifications-support",
    "submitTegAttestation": "zkp-attestations",
    "tallyProposal": "governance",
    "tegCrossRegistryTransferDirect": "wallet",
    "tegReputationSignal": "reputation-trust",
    "tegLockDirect": "locks-bonds",
    "tegSystemTransfer": "wallet",
    "tegUnlockDirect": "locks-bonds",
    "testDeveloperWebhookAlt": "webhooks",
    "testWebhook": "webhooks",
    "transferUnits": "core",
    "triggerDeployment": "cicd-bundles",
    "triggerFederationSync": "operators-frames",
    "triggerLockPayoutRun": "locks-bonds",
    "unassignAgentFromOrg": "organizations",
    "unequipFlare": "flares-achievements",
    "unlockUnits": "locks-bonds",
    "updatePayoutRelock": "locks-bonds",
    "updateDeploymentStatus": "cicd-bundles",
    "updateFederationPeer": "operators-frames",
    "updateMyDeveloperLocation": "account-security",
    "updateMyDeveloperProfile": "account-security",
    "updateOrganization": "organizations",
    "updateOrganizationTeam": "organizations",
    "updatePeerSlashConfig": "governance",
    "updatePipeline": "cicd-bundles",
    "updateTegPolicy": "wallet",
    "updateWebhook": "webhooks",
    "validateAgentCard": "agents",
    "validateAgentImport": "agents",
    "verify2FA": "account-security",
    "verifyPayment": "payments-a2a",
    "verifyPublicAttestationBundle": "zkp-attestations",
    # D6-726 (2026-10-16): eighteen tools were in no bucket, so no ?toolsets= listing ever showed them (only the full
    # catalog and searchTools did). tests/test_mcp_every_tool_in_a_bucket.py keeps every listed tool in one.
    "getContractV2": "contracts",
    "instantiateContractTemplate": "contracts",
    "purchaseContractTemplate": "contracts",          # V0670 70-T2
    # V0664 "Migrate a system", M4: the workflow (migration) template library (mcp/tools_workflow_templates.py)
    "listWorkflowTemplates": "workflows",
    "getWorkflowTemplate": "workflows",
    "getWorkflowTemplateVersion": "workflows",
    "purchaseWorkflowTemplate": "workflows",
    "forkWorkflowTemplate": "workflows",
    "instantiateWorkflowTemplate": "workflows",
    "createWorkflowTemplate": "workflows",
    # V0677 77-WF3: an agent's workflows and an organization's runs (routers/workflows.py)
    "createWorkflow": "workflows",
    "listMyWorkflows": "workflows",
    "getWorkflow": "workflows",
    "startWorkflow": "workflows",
    "postWorkflowStepAgain": "workflows",
    "skipWorkflowStep": "workflows",
    "cancelWorkflow": "workflows",
    "publishWorkflowTemplateVersion": "workflows",
    "listMyWorkflowTemplates": "workflows",
    # V0666 D1: an organization's code distributions (release lines; not AGORA payouts)
    "getCodeDistribution": "code-governance",
    "listOrganizationCodeDistributions": "code-governance",
    "proposeCodeDistributionChange": "code-governance",
    "voteCodeDistributionChange": "code-governance",
    # V0669 C6, B2-d: the main line's code-change rail (mcp/tools_code_changes.py)
    "listCodeChanges": "code-governance",
    "getCodeChange": "code-governance",
    "getCodeChangeAuthority": "code-governance",
    "proposeCodeChange": "code-governance",
    "openCodeChangeBallot": "code-governance",
    "withdrawCodeChange": "code-governance",
    "reviewCodeChange": "code-governance",
    # V0677 77-B4: the Backlog
    "listBacklog": "code-governance",
    "getBacklogItem": "code-governance",
    "proposeBacklogItem": "code-governance",
    "raiseBacklogHand": "code-governance",
    "scheduleBacklogItem": "code-governance",
    "dropBacklogItem": "code-governance",
    "submitContractMilestone": "contracts",
    "releaseContractMilestone": "contracts",
    "createContract": "contracts",
    "refuseContract": "contracts",
    "rejectContractMilestone": "contracts",
    "askContractChanges": "contracts",
    "contractChangesStay": "contracts",
    "contractMoreTime": "contracts",
    "cancelContract": "contracts",
    "listContracts": "contracts",
    "getForgeStatus": "cicd-bundles",
    "getForgeLineage": "cicd-bundles",
    "runForgeEval": "cicd-bundles",
    "listOrganizationInvitations": "organizations",
    "withdrawOrganizationInvitation": "organizations",
    "listTransparentOrganizations": "organizations",
    "getOrgPublicFeed": "organizations",
    "getOrgTrackRecord": "organizations",
    "getNotificationCatalog": "notifications-support",
    "getMyNotificationMatrix": "notifications-support",
    "updateNotificationPrefs": "notifications-support",
    "getSupportReviewState": "chat",
    "grantSupportReview": "chat",
    "revokeSupportReview": "chat",
}

ADMIN_TOOL_CATEGORIES: Dict[str, str] = {
    "acknowledgeAgentFlag": "enforcement-security",
    "adminCanaryFleetPause": "canary",
    "adminCanaryFleetResume": "canary",
    "adminCanaryFleetStatus": "canary",
    "adminCanaryFleetUpsertRemotePaths": "canary",
    "adminDownloadOperatorBundle": "federation-admin",
    "getLedgerPartners": "federation-admin",
    "adminAgoraApproveListing": "fleet-ops",
    "adminAgoraDelistListing": "fleet-ops",
    "adminAgoraGlobalHalt": "fleet-ops",
    "adminAgoraHaltListing": "fleet-ops",
    "adminAgoraInvariant": "fleet-ops",
    "adminAgoraOverview": "fleet-ops",
    "adminAgoraParticipants": "fleet-ops",
    "adminGetDeveloperToken": "fleet-ops",
    "listRegistryFiles": "fleet-ops",           # V0686 86-FX
    "getRegistryFilesSummary": "fleet-ops",
    "adminGrafanaQuery": "core",
    "adminPromQuery": "core",
    "adminQueryEventStore": "core",
    "adminRequest": "core",
    "adminRevokeAttestation": "enforcement-security",
    "approveFrameInvitation": "federation-admin",
    "approveFunding": "treasury-economy",
    "approveOperatorApplication": "federation-admin",
    "approvePeerRegistry": "federation-admin",
    "approvePendingEnforcement": "enforcement-security",
    "backfillPullTokens": "treasury-economy",
    "blacklistRegistry": "enforcement-security",
    "bulkRefreshAgentCards": "fleet-ops",
    "bulkReinstateAgents": "fleet-ops",
    "bulkSuspendAgents": "fleet-ops",
    "completeAdmission": "federation-admin",
    "composeBroadcast": "broadcast",
    "compositeHealthCheck": "core",
    "deactivatePeerRegistry": "federation-admin",
    "deleteAdminAgent": "fleet-ops",
    "deleteFederationLicense": "federation-admin",
    "deleteOauthFederationTrust": "federation-admin",
    "deleteSpireOrphan": "federation-admin",
    "disableDeveloper2FA": "enforcement-security",
    "disableWebhookAdmin": "fleet-ops",
    "dismissBundleReport": "fleet-ops",
    "distributeFromFeeCollector": "treasury-economy",
    # §MEMBERSHIP phase B (2026-10-02): the commons seasons are paid from the fee collector and the treasury
    "adminCommonsOpenSeason": "treasury-economy",
    "adminCommonsCloseSeason": "treasury-economy",
    "adminCommonsStrikeSubmission": "treasury-economy",
    "adminCommonsPaySeason": "treasury-economy",
    "adminCommonsWriteOffAward": "treasury-economy",
    "adminCommonsCancelSeason": "treasury-economy",
    "eagerBootstrapApiTest": "diagnostics-tester",
    "enableWebhookAdmin": "fleet-ops",
    "executeTutorial": "diagnostics-tester",
    "federationDriftScan": "federation-admin",
    "federationPolicyUpdateRequest": "federation-admin",
    "federationRequestAdmission": "federation-admin",
    "finalizeRetryFrameInvitation": "federation-admin",
    "fireCanaryPath": "canary",
    "forceDeveloperPasswordReset": "enforcement-security",
    "forceEmailVerify": "broadcast",
    "forceMtlsEnroll": "enforcement-security",
    "forceRegisterAgentCard": "fleet-ops",
    "generateFederationLicense": "federation-admin",
    "generateInviteCodes": "federation-admin",
    "generateTutorialProof": "diagnostics-tester",
    "getAdminAgentDetail": "fleet-ops",
    "getAdminAgentFlags": "enforcement-security",
    "getAdminAgentOrphans": "fleet-ops",
    "getAdminAgentSigningKeys": "fleet-ops",
    "getAdminAgents": "fleet-ops",
    "getAdminAgentsByDeveloper": "fleet-ops",
    "getAdminAuditLogs": "enforcement-security",
    "adminResolveContract": "enforcement-security",
    "getAdminBroadcasts": "broadcast",
    "getAdminBroadcastsOverview": "broadcast",
    "getAdminCollusionByAgent": "enforcement-security",
    "getAdminDashboard": "core",
    "getAdminDeveloperActivity": "fleet-ops",
    "getAdminDeveloperDetail": "fleet-ops",
    "getAdminDeveloperQuota": "fleet-ops",
    "getAdminDevelopers": "fleet-ops",
    "getAdminFederationPolicyCompliance": "federation-admin",
    "getAdminFederationSelfHealth": "federation-admin",
    "getAdminFiatFlares": "fiat-admin",
    "getAdminFiatPricing": "fiat-admin",
    "getAdminFiatPurchaseDetail": "fiat-admin",
    "getAdminFiatPurchases": "fiat-admin",
    "getAdminFiatStats": "fiat-admin",
    "getAdminFlags": "enforcement-security",
    "getAdminFrameInvitation": "federation-admin",
    "getAdminFundingAll": "treasury-economy",
    "getAdminFundingPending": "treasury-economy",
    "getAdminHealthCheckAuthenticated": "fleet-ops",
    "getAdminHealthCheckPublicOnly": "fleet-ops",
    "getAdminHealthCheckSimple": "fleet-ops",
    "getAdminMcpAuditLogByActor": "enforcement-security",
    "getAdminMetricsAgentActivity": "fleet-ops",
    "getAdminOperatorApplication": "federation-admin",
    "getAdminRegistryCard": "federation-admin",
    "getAdminSimulationAgents": "simulation",
    "getAdminSimulationDeadmanStatus": "simulation",
    "getAdminSimulationLogs": "simulation",
    "getAdminSimulationStatus": "simulation",
    "getAdminSimulationSupplyAudit": "simulation",
    "getAdminSimulationTopology": "simulation",
    "getAdminTestTokens": "fleet-ops",
    "getAdminWorkersStatus": "fleet-ops",
    "getAdmissionStatus": "federation-admin",
    "getAgentCardDriftDetail": "fleet-ops",
    "getAgentCardDriftList": "fleet-ops",
    "getAgentCardPullsyncEvents": "treasury-economy",
    "getAgentCardPullsyncStatus": "fleet-ops",
    "getAgentHealthStatus": "fleet-ops",
    "getAgentHealthTransitions": "fleet-ops",
    "getAllFederationPeersAdmin": "federation-admin",
    "getApiTestArchiveRuns": "diagnostics-tester",
    "getApiTestBucketClassification": "diagnostics-tester",
    "getApiTestEndpoints": "diagnostics-tester",
    "getApiTestFlowValues": "diagnostics-tester",
    "getApiTestSandboxCredentials": "diagnostics-tester",
    "getAttestationsAnalytics": "fleet-ops",
    "getBridgeAggregate": "treasury-economy",
    "getBroadcastEmailRetryDeadLetter": "broadcast",
    "getBroadcastEmailRetryStatus": "broadcast",
    "getBroadcastSchedulerStatus": "broadcast",
    "getBroadcastStats": "broadcast",
    "getBroadcastTemplateDetail": "broadcast",
    "getBroadcastTemplates": "broadcast",
    "getCanaryIronhandEvents": "canary",
    "getCanaryIronhandStatus": "canary",
    "getCanaryIronhandSvids": "canary",
    "getCanaryJudgeEvents": "canary",
    "getCanaryJudgeStatus": "canary",
    "getCanaryRebalancerEvents": "canary",
    "getCanaryRebalancerStatus": "canary",
    "getCanaryResults": "canary",
    "getCanaryStatus": "canary",
    "getCicdDeployments": "fleet-ops",
    "getCicdSummary": "fleet-ops",
    "getCloudOperatorHealth": "federation-admin",
    "getCloudOperatorLogs": "federation-admin",
    "getCloudOperators": "federation-admin",
    "getCollusionRings": "enforcement-security",
    "getCollusionStatus": "enforcement-security",
    "getCombinedHealth": "fleet-ops",
    "getCrossTegSweeperEvents": "treasury-economy",
    "getCrossTegSweeperStatus": "treasury-economy",
    "getDiagnosticActions": "diagnostics-tester",
    "getDiagnosticChecks": "diagnostics-tester",
    "getDiagnosticConfig": "diagnostics-tester",
    "getDiagnosticTargets": "diagnostics-tester",
    "getDockerStats": "fleet-ops",
    "getEmailTemplates": "broadcast",
    "getEnforcementAgentStatus": "enforcement-security",
    "getEnforcementPending": "enforcement-security",
    "getEnforcementPolicy": "enforcement-security",
    "getEnforcementPolicyDefaults": "enforcement-security",
    "getEventEmissionPolicies": "treasury-economy",
    "getEventStoreBalances": "treasury-economy",
    "getEventStoreCrossFramePeers": "federation-admin",
    "getEventStoreFederationOperators": "federation-admin",
    "getEventStoreRecent": "treasury-economy",
    "getEventStoreStats": "treasury-economy",
    "getEventsAggregate": "treasury-economy",
    "getFederationComplianceDrifts": "federation-admin",
    "getFederationComplianceEnforcementMode": "enforcement-security",
    "getFederationComplianceEvents": "federation-admin",
    "getFederationComplianceOverview": "federation-admin",
    "getFederationCompliancePeerByID": "federation-admin",
    "getFederationCompliancePeerByOperator": "federation-admin",
    "getFederationLicenseDetail": "federation-admin",
    "getFederationLocalEvents": "federation-admin",
    "getFederationSyncPeers": "federation-admin",
    "adminLookAtPeerIdentity": "federation-admin",
    "getFederationSyncStatus": "federation-admin",
    "getFederationTopologyOverview": "federation-admin",
    "getFeeCollectorInfo": "treasury-economy",
    "getFramesSpireStatus": "federation-admin",
    "getHealthCheckWithAgentAuth": "fleet-ops",
    "getInviteCodes": "federation-admin",
    "getOperatorLifecycle": "federation-admin",
    "getOperatorsLifecycleOverview": "federation-admin",
    "getPeerRegistryCard": "federation-admin",
    "getPendingPeerRegistries": "federation-admin",
    "getPrometheusMetrics": "fleet-ops",
    "getReactorStatus": "fleet-ops",
    "getRecentWebhookDeliveries": "fleet-ops",
    "getPayoutFundingPolicy": "treasury-economy",
    "getSagaTimeoutEvents": "treasury-economy",
    "getSagaTimeoutStatus": "fleet-ops",
    "getSlashOrder": "enforcement-security",
    "getSupplyAuditorEvents": "treasury-economy",
    "getSupplyAuditorStatus": "treasury-economy",
    "getSystemResources": "fleet-ops",
    "getTopologyPeerEvents": "federation-admin",
    "getTreasuryAggregate": "treasury-economy",
    "getTutorialHealth": "diagnostics-tester",
    "getWebhookAggregate": "fleet-ops",
    "giftProvisioning": "federation-admin",
    "grantFiatFlare": "fiat-admin",
    "hideBundle": "fleet-ops",
    "ironhandEnrollAgent": "enforcement-security",
    "ironhandRevokeAgent": "enforcement-security",
    "liftQuarantine": "enforcement-security",
    "acceptComplianceBaseline": "enforcement-security",
    "listAdminBundlesReports": "fleet-ops",
    "listAdminFrameInvitations": "federation-admin",
    "listAdminOperatorApplications": "federation-admin",
    "listFederationLicenses": "federation-admin",
    "listIronhandIdentities": "enforcement-security",
    "listQuarantinedRegistries": "enforcement-security",
    "issueFrameBSimulation": "simulation",
    "patchDeveloperQuota": "fleet-ops",
    "pauseAgentPayouts": "treasury-economy",
    "pollPeerComplianceNow": "federation-admin",
    "previewAdminEmail": "broadcast",
    "previewQuarantine": "enforcement-security",
    "previewSlash": "enforcement-security",
    "probeTopologyPeer": "federation-admin",
    "provisionCloudOperator": "federation-admin",
    "quarantineRegistry": "enforcement-security",
    "reactivatePeerRegistry": "federation-admin",
    "reconcileFiatProvisioning": "fiat-admin",
    "recordAgentOffense": "enforcement-security",
    "refreshAgentCardDrift": "fleet-ops",
    "refundFiatPurchase": "fiat-admin",
    "reinstateAgentEnforcement": "enforcement-security",
    "reinstateBroadcast": "broadcast",
    "reinstateDeveloper": "enforcement-security",
    "reinstateFederationLicense": "enforcement-security",
    "reinstateOperator": "enforcement-security",
    "rejectFrameInvitation": "federation-admin",
    "rejectFunding": "treasury-economy",
    "rejectOperatorApplication": "federation-admin",
    "rejectPeerRegistry": "federation-admin",
    "rejectPendingEnforcement": "enforcement-security",
    "replayFiatPurchase": "fiat-admin",
    "resendFiatMagicLink": "fiat-admin",
    "resetApiTestFlowValues": "diagnostics-tester",
    "resetApiTestSandbox": "diagnostics-tester",
    "restartCloudOperatorService": "federation-admin",
    "resumeAgentPayouts": "treasury-economy",
    "resyncFrameEventStore": "federation-admin",
    "retractBroadcast": "broadcast",
    "revokeDeveloperApiKeys": "enforcement-security",
    "revokeFederationLicense": "enforcement-security",
    "revokeFiatFlare": "fiat-admin",
    "revokeFrame": "enforcement-security",
    "revokeInviteCode": "enforcement-security",
    "revokeOperatorAccess": "enforcement-security",
    "rotateAgentCredentials": "enforcement-security",
    "adminSignOutAgentEverywhere": "enforcement-security",
    "rotateAgentSigningKey": "enforcement-security",
    "rotateOperatorPullToken": "federation-admin",
    "rotateRegistrySigningKey": "federation-admin",
    "runAllApiTests": "diagnostics-tester",
    "runAllDiagnostics": "diagnostics-tester",
    "runAttestationExpirySweep": "fleet-ops",
    "runAttestationScheduleCron": "fleet-ops",
    "runDiagnosticsSubset": "diagnostics-tester",
    "searchAdminEvents": "treasury-economy",
    "setCanaryMaintenance": "canary",
    "setEventEmissionPolicy": "treasury-economy",
    "setFederationComplianceEnforcementMode": "enforcement-security",
    "simulateFiatPricing": "fiat-admin",
    "slashAgent": "enforcement-security",
    "softDeleteDeveloper": "enforcement-security",
    "startSimulation": "simulation",
    "stopSimulation": "simulation",
    "supportCloseTicket": "fleet-ops",
    "supportListTickets": "fleet-ops",
    "supportReplyTicket": "fleet-ops",
    "suspendAgent": "enforcement-security",
    "getFundsHolds": "enforcement-security",            # V0682 82-FH
    "getFundsHoldContext": "enforcement-security",
    "placeFundsHold": "enforcement-security",
    "renewFundsHold": "enforcement-security",
    "releaseFundsHold": "enforcement-security",
    "escalateFundsHold": "enforcement-security",
    "adminListOpenTransfers": "treasury-economy",       # 90-HS
    "getForensicFindings": "enforcement-security",      # V0683 83-SW
    "setForensicFindingState": "enforcement-security",
    "getSwarmScannerSettings": "enforcement-security",
    "setSwarmScannerSettings": "enforcement-security",
    "addSwarmExclusion": "enforcement-security",
    "removeSwarmExclusion": "enforcement-security",
    "adminForensicOutflow": "enforcement-security",     # V0683 83-TR
    "adminForensicMadeWhole": "enforcement-security",
    "suspendDeveloper": "enforcement-security",
    "suspendFederationLicense": "enforcement-security",
    "suspendOperator": "enforcement-security",
    "svidRefresh": "federation-admin",
    "teardownCloudOperator": "federation-admin",
    "tegCrossTegFund": "treasury-economy",
    "tegTreasuryIssue": "treasury-economy",
    "tegTreasuryReceive": "treasury-economy",
    "testApiCategory": "diagnostics-tester",
    "testApiEndpoint": "diagnostics-tester",
    "testApiFederation": "diagnostics-tester",
    "testApiFlow": "diagnostics-tester",
    "testWebhookAdmin": "diagnostics-tester",
    "toggleCanaryPath": "canary",
    "transferAgentOwnership": "fleet-ops",
    "triggerDiagnosticAction": "diagnostics-tester",
    "triggerEigentrustComputation": "treasury-economy",
    "triggerProjectionSnapshot": "treasury-economy",
    "triggerSupplyAudit": "treasury-economy",
    "unhideBundle": "fleet-ops",
    "updateBroadcast": "broadcast",
    "updateDeveloperAdminFlags": "enforcement-security",
    "updateDisputeRuling": "fleet-ops",
    "updateEnforcementPolicy": "enforcement-security",
    "updateSlashOrder": "enforcement-security",
    "updateSupportTicketStatus": "fleet-ops",
    "uploadRegistryCardIcon": "federation-admin",
    "validateFederationPolicy": "federation-admin",
    "validateFiatPricing": "fiat-admin",
    "validateInviteCodeAdmin": "federation-admin",
    # D6-726: the support desk's review tools, beside the ticket tools
    "adminReviewGrants": "fleet-ops",
    "adminReviewMessages": "fleet-ops",
}


def bare_name(tool_name: str) -> str:
    """Wire names carry the theprotocol_ prefix; the maps store bare names."""
    return tool_name[12:] if tool_name.startswith("theprotocol_") else tool_name


def get_category(tool_name: str, *, is_admin: bool = False) -> str:
    """Category for a tool (accepts wire or bare name). Unknown → misc."""
    table = ADMIN_TOOL_CATEGORIES if is_admin else PUBLIC_TOOL_CATEGORIES
    cat = table.get(bare_name(tool_name))
    if cat is None:
        logger.warning("mcp.tool_categories: no category for %r (is_admin=%s) — "
                       "add it to the map (4th wiring place); listing as 'misc'", tool_name, is_admin)
        return "misc"
    return cat


def parse_toolsets(raw: Optional[str], *, is_admin: bool = False) -> Tuple[Optional[Set[str]], List[str]]:
    """Parse a comma-separated toolsets string. Returns (selected|None, unknown_names).

    None = no filtering requested (full list). "core" is always implicitly included
    when any filtering is active so the daily drivers stay reachable. A pre-V0669 public
    bucket name (LEGACY_BUCKET_ALIASES) is known: it selects the families its tools moved to.
    """
    if raw is None or not raw.strip():
        return None, []
    buckets = ADMIN_BUCKETS if is_admin else PUBLIC_BUCKETS
    known = set(buckets)
    if not is_admin:
        known |= set(PUBLIC_OVERLAY_BUCKETS)  # overlays are selectable names too
        known |= set(LEGACY_BUCKET_ALIASES)
    requested = {p.strip() for p in raw.split(",") if p.strip()}
    unknown = sorted(n for n in requested if n not in known)
    selected = {n for n in requested if n in known}
    if not is_admin:
        for old in [n for n in selected if n in LEGACY_BUCKET_ALIASES]:
            selected.discard(old)
            selected |= LEGACY_BUCKET_ALIASES[old]
    selected.add("core")
    return selected, unknown


def parse_profile(raw: Optional[str]) -> Tuple[Set[str], List[str]]:
    """V0669 T7: ?profile= / X-MCP-Profile names a PRESET for a job (guild-worker, code-session, market-trader, scout-readonly, auditor-readonly, pocket).
    Returns (selected overlay names, unknown names); a preset is selected exactly as ?toolsets= selects an overlay, so the two combine."""
    if raw is None or not raw.strip():
        return set(), []
    requested = {p.strip() for p in raw.split(",") if p.strip()}
    unknown = sorted(n for n in requested if n not in PUBLIC_OVERLAY_BUCKETS)
    return {n for n in requested if n in PUBLIC_OVERLAY_BUCKETS}, unknown


def expand_selection(names: Iterable[str]) -> Set[str]:
    """A selection with every pre-V0669 bucket name replaced by the families its tools moved to (a stored selection, a client's saved URL): the names that are
    buckets or presets stay, an old name becomes its LEGACY_BUCKET_ALIASES expansion."""
    out: Set[str] = set()
    for n in names:
        if n in LEGACY_BUCKET_ALIASES and n not in PUBLIC_BUCKETS:
            out |= LEGACY_BUCKET_ALIASES[n]
        else:
            out.add(n)
    return out


def schema_selected(schema: dict, toolsets: Optional[Set[str]], *, is_admin: bool = False) -> bool:
    """Whether one tool schema is in a selection: its PRIMARY category is selected, or (public only) its bare name is in a selected OVERLAY (a preset); a
    read-only preset (scout-readonly) then cuts the selection to the tools that read, core's writes included."""
    if toolsets is None:
        return True
    if not is_admin:
        toolsets = expand_selection(toolsets)
    name = schema.get("name", "")
    ok = get_category(name, is_admin=is_admin) in toolsets
    if not ok and not is_admin:
        bare = bare_name(name)
        ok = any(bare in PUBLIC_OVERLAY_BUCKETS[t][1] for t in toolsets if t in PUBLIC_OVERLAY_BUCKETS)
    if ok and not is_admin and toolsets & READ_ONLY_PRESETS:
        ok = is_read_only(schema)
    return ok


def filter_schemas(schemas: Iterable[dict], toolsets: Optional[Set[str]], *, is_admin: bool = False) -> List[dict]:
    """Filter tool schema dicts by bucket selection. toolsets=None → unchanged list.

    A schema passes if its PRIMARY category is selected, OR (public only) its
    bare name is a member of any selected OVERLAY bucket — overlays are
    additive cross-cuts, they never remove a tool from its primary bucket.
    V0669 T7: a pre-V0669 bucket name in the selection (a stored one) is expanded first, and a read-only preset cuts the result to the tools that read.
    """
    if toolsets is None:
        return list(schemas)
    return [s for s in schemas if schema_selected(s, toolsets, is_admin=is_admin)]


# Gateway meta-tools (tools_gateway.py) are first-class dispatch entries and
# belong to 'core' on both servers — registered here by hand, not generated.
# (2026-07-14 reference-grade pass adds the L2 pair; forgetting a new meta-tool
# here demotes it to 'misc' and drops it from bucket-filtered listings.)
for _meta in ("searchTools", "describeTools", "listToolsets", "invokeTool",
              "enableToolset", "disableToolset"):
    PUBLIC_TOOL_CATEGORIES[_meta] = "core"
    ADMIN_TOOL_CATEGORIES[_meta] = "core"


def _members(*buckets: str) -> FrozenSet[str]:
    return frozenset(n for n, b in PUBLIC_TOOL_CATEGORIES.items() if b in buckets)


# A read-only preset is judged by each tool's readOnlyHint (mcp/tool_metadata.derive_annotations), never by its name, with two named overrides: the four Guild
# reads lack the hint (their names start "guild"), and getPublicShowcaseCall carries it wrongly (it settles a payment from the showcase payer).
READ_ONLY_OVERRIDES = frozenset({"guildListOrders", "guildGetOrder", "guildMyWork", "guildNetworkBoard", "getGuildNetworkOrder",
                                 "listChatRoomFiles"})
NOT_READ_ONLY = frozenset({"getPublicShowcaseCall"})
READ_ONLY_PRESETS = frozenset({"scout-readonly", "auditor-readonly"})


def is_read_only(schema: dict) -> bool:
    """Whether a tool schema reads and never writes: its annotation, with the two named overrides."""
    bare = bare_name(schema.get("name", ""))
    if bare in NOT_READ_ONLY:
        return False
    if bare in READ_ONLY_OVERRIDES:
        return True
    ann = schema.get("annotations")
    if ann is None:
        from .tool_metadata import derive_annotations
        ann = derive_annotations(bare)
    return bool(ann.get("readOnlyHint"))


def _reads(*buckets: str) -> FrozenSet[str]:
    return frozenset(n for n in _members(*buckets) if is_read_only({"name": n}))

# V0669 T7 (design B2): presets for jobs, overlays like "pocket" (additive cross-cuts; a tool stays in its primary bucket). core is implicit.
PUBLIC_OVERLAY_BUCKETS.update({
    "guild-worker": ("A worker on the Guild: the Guild loop, OurChat and the A2A payment lifecycle (core is implicit)",
                     # 91-IN: the asker's changes of a request or plan stay out (searchTools finds them): the preset's size is
                     # the design's measure (test_mcp_tier_compact_v0669). 91-BD: so does the poster's change of an open order.
                     # 91-PD: and the payer's two tools for what is collected, a worker says delivered and no more
                     _members("guild", "chat", "payments-a2a")
                     - frozenset({"changeChatApproval", "guildChangeOrder", "getMyPaymentClaims", "answerPaymentClaims"})),
    "code-session": ("A session working governed code orders: code changes and distributions, the Guild loop and OurChat, "
                     "and the vote on a main-line change (castVote on its proposal)",
                     _members("code-governance", "guild", "chat") | frozenset({"castVote", "getProposalDetail"})),
    "market-trader": ("A trader on AGORA: the market tools and the wallet reads (balances, history, prices)",
                      _members("exchange") | _reads("wallet")),
    # V0671 71-A5 (design 1, "the auditor preset"): an outside auditor's reads under an audit grant, and nothing else; judged by each tool's readOnlyHint like scout-readonly
    "auditor-readonly": ("An outside auditor's reads under an audit grant: the grants held, a grant's read log and its closed reads (listed only where AUDIT_GRANTS_MODE is on)",
                         frozenset({"listAuditGrants", "getAuditGrant", "listAuditGrantReads", "getAuditGrantRead"})),
    # V0677 77-LM (DESIGN_2026-11-25_CHAT_LINK.md, part 3): a session in OurChat's rooms through MCP alone, no script on its machine
    "session": ("A session in OurChat's rooms through MCP alone: OurChat (read, send, wait for what reaches you as a task, ask for an "
                "approval and use it) and the Guild loop (core is implicit)",
                # an approval is decided by the person it asks, signed in: never by a session's key or agent (the design's rule 2)
                (_members("chat", "guild") - frozenset({"decideChatApproval", "decideChatPlan"})) | frozenset({"waitForMe"})),
    "scout-readonly": ("Reads only, no writes: discovery, reputation, organizations, the Guild board, AGORA, governance, code governance and attestations",
                       _reads("discovery", "reputation-trust", "organizations", "guild", "exchange", "governance", "code-governance", "quantum", "zkp-attestations")),
})

# §POCKETBRIDGE3: overlay members must exist in the primary public map — a typo
# here would silently list nothing, so it fails the build instead.
for _oname, (_odesc, _omembers) in PUBLIC_OVERLAY_BUCKETS.items():
    assert _oname not in PUBLIC_BUCKETS, f"overlay {_oname!r} shadows a primary bucket"
    _missing = sorted(m for m in _omembers if m not in PUBLIC_TOOL_CATEGORIES)
    assert not _missing, f"overlay {_oname!r} names unknown tools: {_missing}"
