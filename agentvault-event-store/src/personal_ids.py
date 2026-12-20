"""Personal ids in the store's PUBLIC answers (§SECBATCH wave 2, 2026-10-16): the store's side of the registry's D6-606.

A developer's TEG account id is built from the developer's e-mail address (the registry's identifiers.developer_teg_did:
`did:theprotocol:<address with @ written _at_>`), and an event can carry a plain address too (an invitation). The
registry withholds both from its public reads since wave 1; the store's websocket, which every frame's console opens
without credentials through its public /ws/events lane, still streamed them. This module is the same rule for the
store's public answers: an e-mail-derived account id becomes `account:<16 hex>`, an HMAC-SHA256 that is stable on this
store and can neither be turned back into the address nor tested against a guessed one (a plain hash of an address
can), and an address becomes "[address withheld]". Stored events are never changed: the ledger and its authenticated
readers keep the real ids.

The key is the store's INTERNAL_API_KEY (every worker of a store holds the same one, so an account has one public id per
store); a store without a usable key uses a random key per process, never an unkeyed hash. SEC-12 (2026-10-17): the
frame's registry keys its own public id (identifiers.public_account_id) with this same key, which it presents on every
event it writes here (its EVENT_STORE_API_KEY), so an account shows one id on the registry's public reads and in this
store's public stream. Neither resolves to the account, by design; this formula and that one must stay the same.

V0687 87-EV: a public answer also withholds what a person typed about an act (a reason, a note), where an event stored by an
earlier release carries it. The registry withholds the same fields by the same tables (its identifiers.py, from ACT_WORDS to
without_act_words); tests/test_public_stream_withholds_act_words_v0687.py holds the number that the registry's test of them
holds, so a change on one side is made on both.
"""
import hashlib
import hmac
import re
import secrets

_EMAIL_DERIVED_DID_RE = re.compile(r"did:theprotocol:[^\s\"<>/?#:,;()\[\]{}]*_at_[^\s\"<>/?#:,;()\[\]{}]*")
# The registry's limits (its identifiers.py): 64 characters before the sign, 63 in a label, ten labels after the first. No real
# address is longer, and a long text costs the time of one pass over it.
_EMAIL_ADDRESS_RE = re.compile(r"[A-Za-z0-9.!#$%&*+=?^_`{|}~'-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,10}")
PUBLIC_ACCOUNT_PREFIX = "account:"
EMAIL_WITHHELD = "[address withheld]"
_MIN_KEY_LEN = 16
_PROCESS_KEY = secrets.token_bytes(32)

# V0687 87-EV: the fields of an event that once carried what a person typed about an act (or about a dispute, 87-DR), by
# the event's type. An event written since then names a row of its registry's audit log instead, and such a field is gone or
# holds one of ACT_CODES. Two of them come from a caller nobody knows yet, a frame's invitation and a payment message that is
# refused: what such a caller typed and the address they called from stay on the registry's own record (87-EV2).
ACT_WORDS = {
    "AdminBulkRefreshCards": ("reason",),
    "AdminDirectNoticeSent": ("title",),
    "AgentFlagAcknowledged": ("ack_notes",),
    "AgentHardDeleted": ("reason",),
    "AgentOwnershipTransferred": ("reason",),
    "AgentReinstated": ("prior_reason",),
    "AgentSuspended": ("reason",),
    "AttestationRevoked": ("revoked_reason",),
    "CommanderFlaggedDrift": ("note",),
    "ComplianceBaselineAccepted": ("reason",),
    "ComplianceEnforcementModeChanged": ("reason",),
    "CrossTEGTreasuryFunded": ("reason",),
    "DeveloperDeleted": ("reason",),
    "DeveloperDisable2FA": ("reason",),
    "DeveloperReinstated": ("prior_reason",),
    "DeveloperSuspended": ("reason",),
    "DisputeFiled": ("brief_description", "reason"),
    "DisputeResolved": ("ruling_note",),
    "DisputeRulingCorrected": ("note",),
    "EventEmissionPolicyUpdated": ("description",),
    "FederationLicenseSuspended": ("reason",),
    "FederationPolicyUpdated": ("change_summary",),
    "FiatPricingConfigUpdated": ("note",),
    "FiatProviderSignatureFailed": ("error", "source_ip"),
    "FrameFederationRevoked": ("reason",),
    "FrameInvitationRejected": ("initiator_name", "reason"),
    "FrameInvitationRequested": ("initiator_ip", "initiator_name"),
    "FundingRequestCreated": ("reason",),
    "FundingRequestRejected": ("reason",),
    "LockForceUnlocked": ("reason",),
    "OperatorApplicationRevoked": ("reason",),
    "OperatorCliAction": ("action", "actor_host", "actor_user", "cli_version", "extra"),
    "PeerRegistryDeactivated": ("reason",),
    "ProvisioningGifted": ("reason",),
    "RegistryBlacklisted": ("reason",),
    "RegistryQuarantined": ("reason",),
    "RegulatoryAuthorizationRevoked": ("reason",),
    "SlashWaterfallChanged": ("reason",),
    "StakeForceUnstaked": ("reason",),
    "TokensIssued": ("reason",),
    "TreasurySlashReceived": ("reason",),
    "UnitsIssued": ("reason",),
}
# the same, only where the event names the one organization the notice was for: a broadcast to everyone is public by itself
ACT_WORDS_TARGETED = {"AdminBroadcastSent": ("target_org_id", ("title",))}
# an id the caller typed, unchecked until V0687: it stays when it has an id's shape
ACT_IDS = {"DisputeFiled": ("avtp_transaction_id",), "EnforcementActionCreated": ("dispute_id",),
           "TreasurySlashReceived": ("reference_id",)}
_ID_SHAPE_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
# the registry's own words for why an act happened: the only values such a field may hold in an event. The second line is
# what the Treasury page offers for an issue and for a return.
ACT_CODES = frozenset({
    "admin_deactivated", "admin_reactivated", "administrator", "auto_revival", "enforcement_slash", "licence_deleted", "manual",
    "owner_deactivated", "policy_drift", "replaced", "reward_claim", "treaty_severed", "trust_policy",
    "admin_clawback", "admin_grant", "audit_correction", "dispute_compensation", "dispute_slash", "fee_collection",
    "genesis_grant", "penalty"})
WORDS_WITHHELD = "[text withheld]"
# a signal on a transaction once carried the sender's words behind its value; what names the transaction stays
_SIGNAL_WORDS_RE = re.compile(r"(reputation_signal:[+-]?1):(?!tx:[A-Za-z0-9-]{1,64}\Z).+", re.S)

# The ledger's own event (LedgerBalanceChanged) names what moved the units by its `kind`. Five movers build it from the reason
# their caller gives: since V0687 the ledger says one of these codes, and `<mover>other` for any other reason. A PUBLIC answer
# tells an event stored before in the same words. The tables are the ledger's (teg_core_service/core/event_kinds.py); the
# auditor's public breakdown keeps them too (Agents/TheAuditor/src/auditor/ledger_kinds.py, compared with these by its test).
LEDGER_KINDS = frozenset({
    "mint", "dispute_comp", "slash", "burn",
    "transfer", "reward_claim", "stake_lock", "stake_unlock", "bridge_lock", "bridge_unlock",
    "cross_teg_credit", "cross_teg_lock_async", "cross_teg_refund", "cross_teg_reverse",
    "cross_teg_escrow_lock", "cross_teg_escrow_release", "cross_teg_escrow_compensate",
    "escrow_negative_lock_clamp", "escrow_reconcile_release", "mixed", "unknown"})
LEDGER_MOVERS = ("treasury_rcv_", "treasury_", "fee_dist_", "reward_", "exchange_")
LEDGER_REASONS = frozenset({
    "account_deletion_forfeit", "achievement", "allocation", "bond_release", "bond_unlock", "canary_prefund",
    "canary_rebalance", "canary_refill", "canary_sweep", "cicd_template", "commons", "contract_escrow", "contract_refund",
    "contract_settle", "dispute_compensation", "dispute_slash", "enforcement_slash", "escrow_hold", "fiat_purchase",
    "flare_shop", "force_unstake_penalty", "fx_router_keeper_topup", "gateway_float_topup", "genesis_grant", "guild_escrow",
    "guild_refund", "guild_settle", "manual", "manual_payout", "reputation_bond", "reward", "route_refund_fee",
    "showcase_visitor_expired", "staking_reward", "tutorial_grant",
    "admin_clawback", "admin_grant", "audit_correction", "fee_collection", "operator_share", "penalty",
    "dividend_pay", "dividend_pot", "dividend_repat_park", "ipo_deposit", "ipo_proceeds", "ipo_refund", "listing_fee",
    "listing_fee_settle", "order_deposit", "order_refund", "order_refund_park", "org_treasury_fund", "org_treasury_fund_out",
    "org_treasury_remit", "org_treasury_remit_out", "org_treasury_sweep", "org_treasury_sweep_out", "passport_deposit",
    "trade_fee_org", "trade_fee_proto", "trade_maker_rebate", "trade_maker_rebate_passport", "trade_payout",
    "trade_payout_passport", "treasury_sweep", "treasury_sweep_out", "treasury_transfer", "treasury_transfer_out"})


def ledger_kind(kind):
    """The kind of a ledger event as the ledger names it since V0687: one of its codes, or the mover and `other`."""
    if not isinstance(kind, str):
        return "other"
    if kind in LEDGER_KINDS:
        return kind
    mover = next((m for m in LEDGER_MOVERS if kind.startswith(m)), "")
    reason = kind[len(mover):].split(":", 1)[0]
    return mover + (reason if mover and reason in LEDGER_REASONS else "other")


def act_id(value):
    """`value` when it has an id's shape, else None: what an event may say where a caller hands over a reference."""
    return value if isinstance(value, str) and _ID_SHAPE_RE.match(value) else None


def without_act_words(event_type, data):
    """The data of an event without what a person typed (ACT_WORDS): a listed field keeps one of ACT_CODES, nothing else,
    and the ledger's event the code of its kind."""
    if not isinstance(event_type, str) or not isinstance(data, dict):
        return data
    if event_type == "LedgerBalanceChanged" and data.get("kind") is not None:
        return {**data, "kind": ledger_kind(data["kind"])}
    fields = ACT_WORDS.get(event_type, ())
    named, then = ACT_WORDS_TARGETED.get(event_type, (None, ()))
    if named and data.get(named):
        fields += then
    ids = ACT_IDS.get(event_type, ())

    def shown(k, v):
        if v in (None, "") or not (k in fields or k in ids):
            return v
        if (act_id(v) if k in ids else isinstance(v, str) and v in ACT_CODES):
            return v
        return WORDS_WITHHELD
    return {k: shown(k, v) for k, v in data.items()} if fields or ids else data


def _key() -> bytes:
    from . import internal_key

    current = str(internal_key._CURRENT or "")
    return current.encode() if len(current) >= _MIN_KEY_LEN else _PROCESS_KEY


def is_email_derived_account_id(account_id) -> bool:
    """True for a TEG account id built from an e-mail address: no agent DID carries `_at_`."""
    return isinstance(account_id, str) and _EMAIL_DERIVED_DID_RE.fullmatch(account_id.strip()) is not None


def carries_personal_id(value: str) -> bool:
    """True when a string holds an e-mail-derived account id or an e-mail address anywhere in it."""
    return isinstance(value, str) and bool(
        ("_at_" in value and _EMAIL_DERIVED_DID_RE.search(value)) or ("@" in value and _EMAIL_ADDRESS_RE.search(value))
    )


def public_account_id(account_id: str) -> str:
    mac = hmac.new(_key(), b"public-account-id\x00" + account_id.strip().encode(), hashlib.sha256).hexdigest()
    return f"{PUBLIC_ACCOUNT_PREFIX}{mac[:16]}"


def withhold_personal_ids(value):
    """A copy of a JSON value fit for a public answer: every e-mail-derived account id becomes its public_account_id and
    every e-mail address is withheld, in values and in keys, at any depth.

    V0687 87-EV: an event in it (an object with an `event_type` and a `data`) also loses what a person typed about an act
    (without_act_words), and a signal the sender's words behind its value."""
    if isinstance(value, str):
        if value.startswith("reputation_signal:"):
            value = _SIGNAL_WORDS_RE.sub(lambda m: f"{m.group(1)}:{WORDS_WITHHELD}", value)
        if "_at_" in value:
            value = _EMAIL_DERIVED_DID_RE.sub(lambda m: public_account_id(m.group(0)), value)
        if "@" in value:
            value = _EMAIL_ADDRESS_RE.sub(EMAIL_WITHHELD, value)
        return value
    if isinstance(value, dict):
        if "event_type" in value and "data" in value:
            value = {**value, "data": without_act_words(value["event_type"], value["data"])}
        return {withhold_personal_ids(k): withhold_personal_ids(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [withhold_personal_ids(v) for v in value]
    return value
