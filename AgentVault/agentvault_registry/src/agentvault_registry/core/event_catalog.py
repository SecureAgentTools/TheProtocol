"""The ledger event types this code emits, by emitter (W3, agentvault2-d6, 2026-10-25: the event emission
policy hardened, with a console page that shows the exact configuration).

REGISTRY_EMITS and TEG_EMITS are what an AST walk of the registry's and the TEG's source finds: every emit call whose type
is a literal, through the helpers that pass a type on (tests/test_emission_policy_catalog.py pins both sets against the
source, both ways: a new emit needs its entry here and a policy row from a migration; an emit removed takes its entry
with it). The emission gate (event_emitter._get_emission_policy), the boot check (event_emitter.emission_policy_boot_check)
and the admin read (services/emission_policy_view.py) compare these with the event_emission_policies table.

TEG_ALWAYS_ALLOWED is the TEG's own allow that no row overrides (agentvault_teg_layer_mvp event_emitter: its outbox emits
LedgerBalanceChanged whatever the table says). BALANCE_MOVING is event_emitter.BALANCE_MOVING_EVENT_TYPES, the event
store's set: a type in it is counted by the balance projection and may never be marked skip_in_projection."""

REGISTRY_EMITS = frozenset({   # 292 types (V0691 91-CH2: an organization proposes, signs and ends a proposal, +3) (V0691 91-CH2: an organization lets a dispute go, +1) (V0691 91-QR: the one-way frame transfer's opening event left with its sender, -1) (V0691 90-SM C1: a route whose converted sum is held, +1) (V0686 86-TX: the receipt of an A2A payment to another network, +1) (V0682 82-FH: the funds hold's three acts, +3) (V0679 79-CD0: the compliance checks' four state changes, +4) (V0677 77-H1: the door's permit issue, +1) (V0677 cut: AgentHeartbeat out, 77-HB2's heartbeat writes presence only) (V0677 77-HB1: LedgerProbe, the ledger-write check's own event) the registry emits (V0669: the agent door's audit events, +3) (V0669 T6: the organization's audit events, +23) (V0658 (k): SlashMoved) (V0651 (p): the token bridge's three left with it; their
                               # policy rows stay as history, and BridgeTransferExpired stays: the expiry worker)
    "A2APaymentAuthorized", "A2APaymentSettled", "AccountAnonymized", "AccountDeletionRequested", "AdminBroadcastEdited",
    "AdminBroadcastRetracted", "AdminBroadcastSent", "AdminBulkRefreshCards", "AdminDirectNoticeSent",
    "AgentActTokenMinted", "AgentAutoEnrolled", "AgentCapabilityAttenuated", "AgentCapabilityCircuitBreakerTripped",
    "AgentCapabilityConsumed", "AgentCapabilityIssued", "AgentCapabilityRevoked", "AgentCardJWSVerifyFailed",
    "AgentCardPersistentDrift", "AgentCardPulled", "AgentCloned", "AgentCreated", "AgentCredentialReset",
    "AgentCredentialsRotated", "AgentDelegationGranted", "AgentDelegationRevoked", "AgentExported",
    "AgentFlagAcknowledged", "AgentFlaggedForJWSFailures",
    "AgentFundsEscalated", "AgentFundsHeld", "AgentFundsReleased",     # V0682 82-FH: services/funds_hold
    "AgentHardDeleted", "AgentImported",
    "AgentMtlsEnrolled", "AgentMtlsRevoked", "AgentOnboarded", "AgentOwnershipTransferred",
    "AgentReachabilityChanged",     # V0677 77-HB3: the reading's change (AgentHeartbeat left with 77-HB2; its row stays as history)
    "AgentReinstated",
    "AgentSigningKeyRotated", "AgentSpawned", "AgentStatusChanged", "AgentSuspended", "AgentUpdated",
    "AgentXRegDelegationIssued", "AgentXRegDelegationReceived", "AgentXRegDelegationRevoked", "AttestationDueReminder",
    "AttestationExpired", "AttestationReputationClawed", "AttestationRevoked", "AttestationSubmitted",
    "BridgeTransferExpired", "BundleCreated", "BundleDeleted", "BundleDownloaded", "BundleRated", "BundleReported",
    "BundleVisibilityChanged", "CICDNotificationSent", "CanaryRebalancerErrored", "CanaryRebalancerFunded",
    "CommandCenterAction", "CommandCenterProbe", "CommanderFlaggedDrift", "CommonsAwardPaid", "CommonsSeasonClosed",
    "CommonsSeasonOpened", "ComplianceBaselineAccepted", "ComplianceBaselineRecorded", "ComplianceCheckCleared", "ComplianceCheckDrift",
    "ComplianceCheckSoon", "ComplianceCheckUnreadable", "ComplianceDryRunDrift",
    "ComplianceEnforcementModeChanged", "CompliancePollCycleCompleted", "ContractAccepted", "ContractAgreed",
    "ContractCancelled", "ContractCompleted", "ContractCreated", "ContractDisputed", "ContractExpired",
    "ContractFailed", "ContractMilestoneReleased", "ContractMilestoneSubmitted", "ContractMirrored", "ContractOffered",
    "ContractResolved", "ContractTemplatePublished", "ContractTemplatePurchased", "ContractWorkSubmitted",
    "CrossFrameTransferRefunded", "CrossFrameTransferReversed",
    "CrossFrameTransferSettled", "CrossRegistryBlockedBySuspension", "CrossRegistryTransferCompleted",
    "CrossTEGTreasuryFunded", "DailyDistributionCompleted", "DeploymentStatusUpdated", "DeploymentTriggered",
    "DeploymentWebhookExhausted", "DeveloperAdminFlagsChanged", "DeveloperDeleted", "DeveloperDisable2FA",
    "DeveloperForceEmailVerify", "DeveloperForcePasswordReset", "DeveloperReinstated", "DeveloperRevokeApiKeys",
    "DeveloperSuspended", "DisputeCompensationApplied", "DisputeCompensationDeferred", "DisputeCompensationMinted",
    "DisputeCompensationRequest", "DisputeFiled", "DisputeResolved", "DisputeRulingCorrected", "DisputeSlash", "EigenTrustSignal",
    "EnforcementActionCreated", "EnforcementSlashWaterfallApplied", "EnforcementSlashWaterfallPlanned",
    "EventEmissionPolicyUpdated", "EvidenceSubmitted", "ExchangeCircuitBreakerSet", "ExchangeDividendDeclared",
    "ExchangeDividendPaid", "ExchangeListingApproved", "ExchangeListingCreated", "ExchangeListingHalted",
    "ExchangeOrderCancelled", "ExchangeOrderPlaced", "ExchangePriceBandSet", "ExchangeProposalOpened",
    "ExchangeProposalTallied", "ExchangeShareRefloated", "ExchangeSharesIssued", "ExchangeSharesSplit",
    "ExchangeStopTriggered", "ExchangeTradeExecuted", "ExchangeVoteCast", "FederationLicenseReinstated",
    "FederationLicenseSuspended", "FederationPolicyUpdated", "FederationStateDriftDetected", "FiatPricingConfigUpdated",
    "FiatProviderSignatureFailed", "FiatPurchaseDisputed", "FiatPurchaseInitiated", "FiatPurchaseRefunded",
    "FiatPurchaseSettled", "FiatRoutedSettlementCompleted", "FiatRoutedSettlementInitiated",
    "FrameFederationEstablished", "FrameFederationRevoked", "FrameInvitationApproved", "FrameInvitationRejected",
    "FrameInvitationRequested", "FundingRequestApproved", "FundingRequestCreated", "FundingRequestRejected",
    "FxRouteDeadLettered", "FxRouteRefunded", "FxRouteSettled", "FxRouteStranded", "FxSwapRefunded", "FxSwapSettled",
    "GovernancePolicyChangeApplied", "GovernancePolicyChangeFailed", "GuildBidPlaced", "GuildCredentialReceived",
    "GuildOrderAwarded", "GuildOrderCancelled", "GuildOrderDisputed", "GuildOrderPosted", "GuildOrderRaised", "GuildOrderResolved",
    "GuildOrderSettled", "GuildWorkSubmitted", "LedgerProbe", "OperatorApplicationRevoked", "OperatorCliAction", "OperatorRenamed",
    "OrganizationAgentAuthorityBulkApplied", "OrganizationAgentAuthorityBulkRevoked", "OrganizationCreated",
    "OrganizationDeleted", "OrganizationMemberInvited", "OrganizationMemberJoined", "OrganizationMemberRemoved",
    "OrganizationMemberRoleChanged", "OrganizationOwnershipTransferCancelled", "OrganizationOwnershipTransferDeclined",
    "OrganizationOwnershipTransferExpired", "OrganizationOwnershipTransferInitiated",
    "OrganizationOwnershipTransferred", "OrganizationTreasuryFunded", "OrganizationTreasuryRemitted",
    "OrganizationWorkOrderRoomNamed", "OrganizationWorkOrderPayoutDisputed", "OrganizationWorkOrderHeldPayoutEnded",
    "OrganizationDoorPermitIssued",
    "OrganizationAgentAssigned", "OrganizationAgentMarkChanged", "OrganizationAgentRequestAccepted", "OrganizationAgentRequestDeclined", "OrganizationAgentRequestWithdrawn", "OrganizationAgentRequested", "OrganizationAgentUnassigned", "OrganizationApproverChanged", "OrganizationInvitationRevoked", "OrganizationLogoChanged", "OrganizationLogoRemoved", "OrganizationSettingsChanged", "OrganizationTeamCreated", "OrganizationTeamDeleted", "OrganizationTeamMemberAdded", "OrganizationTeamMemberRemoved", "OrganizationTeamUpdated", "OrganizationTreasuryCreated", "OrganizationUpdated", "OrganizationWorkOrderAwarded", "OrganizationWorkOrderCancelled", "OrganizationWorkOrderChangesAsked", "OrganizationWorkOrderLetGo", "OrganizationWorkOrderProposed", "OrganizationWorkOrderProposalSigned", "OrganizationWorkOrderProposalEnded", "OrganizationWorkOrderAnswered", "OrganizationWorkOrderWordsRemoved", "OrganizationWorkOrderExtended", "OrganizationWorkOrderMoreTime", "OrganizationWorkOrderPosted", "OrganizationWorkOrderRaised", "OrganizationWorkOrderVerified",
    "OrganizationTreasurySwept", "OrphanedListingsSwept", "PeerRegistryDeactivated", "PeerRegistryReactivated",
    "PeerRegistryUrlAutoCorrected", "PeerSlashConfigUpdated", "PeerTopologyRefreshed", "PeerTrustActionApplied",
    "PeerTrustActionObserved", "PeerTrustStateChanged", "PhoneSessionEnded", "PhoneSessionStarted", "PipelineCreated",
    "PipelineDeleted", "PipelineUpdated", "ProjectionSnapshot", "ProposalAutoTallied", "ProposalCreated",
    "ProposalTallied", "ProvisioningGifted", "RegistryBlacklisted", "RegistryCardUpdated", "RegistryFederated",
    "RegistryQuarantineLifted", "RegistryQuarantined", "RegulatoryAuthorizationRecorded",
    "RegulatoryAuthorizationRevoked", "RegulatoryCountersignBroken", "ReputationBondDeposited",
    "ReputationBondForfeited", "ReputationBondMatured", "ReputationBondReleased", "ReputationBondUnlocked",
    "ReputationChanged", "RewardsAutoCompoundSkipped", "RewardsAutoCompounded", "RewardsDistributed",
    "SettlementCompensationMinted", "SettlementFinalized", "SettlementRolledBack", "SettlementSagaInitiated",
    "SettlementSagaTimedOut", "SettlementSlashConfirmed", "SettlementSlashFailed", "SettlementSlashRequested",
    "SettlementTimeout", "SlashMoved", "SlashWaterfallChanged", "StakeForceUnstaked", "SupplyInvariantBreach",
    "TokensIssued", "TokensStaked", "TokensTransferred", "TokensUnstaked",
    "TransactionFeeCollected", "TreasuryBankruptcyQuarantineTriggered", "TreasuryQuarantineLifted",
    "TreasurySlashReceived", "VersionActivated", "VersionCreated", "VersionRolledBack", "VoteCast",
    "WorkflowTemplatePurchased",  # V0664 M4: services/workflow_templates.Library.purchase
})

TEG_EMITS = frozenset({   # 13 types the TEG emits (its gate refuses those its row gives to the registry)
    "AgentCreated", "AgentUpdated", "CrossTEGCoordinationCommitResumed", "CrossTEGStaleOutflowSwept", "CrossTEGStaleSwept", "ExchangeOrphanExrefLegSwept",
    "LedgerBalanceChanged", "NegativeEscrowLockClamped", "OrphanedEscrowLockReleased", "TokensIssued", "TokensStaked",
    "TokensTransferred", "TokensUnstaked"
})

TEG_ALWAYS_ALLOWED = frozenset({"LedgerBalanceChanged"})

ALL_EMITTED = REGISTRY_EMITS | TEG_EMITS
