"""Canonical identifier helpers — single source of truth for derived DIDs.

Keeping the developer→wallet mapping in ONE place is what makes the TEG wallet
init durable: the verify-time initialization and every developer-initiated TEG
operation must address the *same* account, or the initialized wallet is a
phantom the developer never transacts with.
"""

import os
import re
import uuid
from typing import Optional

# ─── §DIDWIDEN (2026-09-06) — THE ONE random agent-DID generator ────────────
# Every freshly minted agent DID (create_agent, spawn, fiat onramp, bundle
# restore, clone) comes from here. Two suffix shapes exist in the wild and BOTH
# stay valid forever: a DID is an opaque string everywhere it is stored,
# compared or routed; nothing parses the suffix.
#   legacy  (minted before 2026-09-06): 8-4-4-4 hex, 80 random bits
#           (secrets.token_hex(4)-(2)-(2)-(2)); 39 chars under did:theprotocol:
#   current (§DIDWIDEN):                a canonical uuid4, 8-4-4-4-12,
#           122 random bits; 52 chars under did:theprotocol:
# Why: the DID carries no issuer component, so every frame in a federation draws
# from ONE shared random space with no coordination. 80 bits was fine against
# accident (birthday bound ~n²/2^81) but the whitepaper promised <uuid>; the
# issuer-bound namespace (did:theprotocol:<frame>:<uuid>) is the structural fix
# and is PLANNED for the fresh standup (PLAN_2026-09-06_DID_ISSUER_NAMESPACE.md).
AGENT_DID_METHODS = ("theprotocol", "cos")

_HEX = "[0-9a-f]"
LEGACY_DID_SUFFIX_RE = re.compile(rf"^{_HEX}{{8}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{4}}$")
UUID4_DID_SUFFIX_RE = re.compile(rf"^{_HEX}{{8}}-{_HEX}{{4}}-4{_HEX}{{3}}-[89ab]{_HEX}{{3}}-{_HEX}{{12}}$")

# ─── The ISSUER segment (item 1, his approval 2026-09-06) ─────────────────────
# did:theprotocol:<issuer>:<uuid4> — the issuer is the minting frame's SPIFFE trust
# domain (lowercase, DNS-shaped), the one name every federation channel already
# proves with mTLS. Two frames cannot collide by construction, and a peer that
# presents a namespace it does not own is refusable at ingest (the guard).
# Unset ⇒ the two-segment uuid4 form; every older shape stays valid for life.
DID_ISSUER_ENV = "DID_ISSUER_NAMESPACE"
ISSUER_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,61}[a-z0-9])?$")
# Second segments that already exist and are NOT issuers (deterministic system DIDs):
RESERVED_ISSUERS = frozenset({
    "operator", "cloud", "org", "agora-gateway", "developer", "api-tester", "system", "teg",
    "treasury", "gateway", "fx", "fee", "fee_collector", "admin", "registry", "frame", "template",
    "limit-test",       # V0691 91-GL: the receivers of a limit test's desk (services/limit_test_desk.RECEIVER_PREFIX), never an agent
})
# Every method-specific id shape that is a VALID agent DID today (the acceptance rule):
#   <8-4-4-4>  ·  <uuid4>  ·  <issuer>:<uuid4>  ·  the deterministic system forms ([a-z0-9_][a-z0-9_-]{2,80})
AGENT_DID_PATTERN_STR = r"^did:(theprotocol|cos):(?:[a-z0-9][a-z0-9.-]{0,61}[a-z0-9]:)?[a-z0-9_][a-z0-9_\-]{2,80}$"
AGENT_DID_PATTERN = re.compile(AGENT_DID_PATTERN_STR)


def valid_issuer(issuer) -> bool:
    return isinstance(issuer, str) and bool(ISSUER_RE.match(issuer)) and issuer not in RESERVED_ISSUERS


def registry_issuer() -> Optional[str]:
    """This registry's issuer namespace (``DID_ISSUER_NAMESPACE``), or None when unset.

    A set-but-invalid value is a misconfiguration and raises — a frame must never
    mint under a namespace the guard would refuse (see assert_issuer_posture).
    """
    raw = (os.environ.get(DID_ISSUER_ENV) or "").strip().lower()
    if not raw:
        return None
    if not valid_issuer(raw):
        raise ValueError(f"{DID_ISSUER_ENV}={raw!r} is not a valid issuer namespace (DNS-shaped, lowercase, not reserved)")
    return raw


def assert_issuer_posture() -> Optional[str]:
    """G2 — the boot check. The issuer must be the frame's own SPIFFE trust domain.

    Returns the issuer (or None when unset). Raises RuntimeError on a mismatch so the
    registry refuses to start rather than mint DIDs a peer would drop.
    """
    issuer = registry_issuer()  # raises on a malformed value
    if issuer is None:
        return None
    td = (os.environ.get("SPIRE_TRUST_DOMAIN") or "").strip().lower()
    if td and td != issuer:
        raise RuntimeError(
            f"{DID_ISSUER_ENV}={issuer!r} does not equal SPIRE_TRUST_DOMAIN={td!r}: the issuer segment is the "
            "trust domain mTLS proves — refusing to start (fix the env, never the check)"
        )
    return issuer


def generate_agent_did(did_method: str = "theprotocol", issuer: Optional[str] = None) -> str:
    """Mint a fresh random agent DID: ``did:<method>:<uuid4>`` or, with an issuer,
    ``did:<method>:<issuer>:<uuid4>``.

    Raises ValueError on an unsupported method (the create_agent 400 depends on
    that message shape) or an invalid issuer. Uniqueness against rows that already
    exist locally is the caller's job — see ``routers.onboarding.mint_unique_agent_did``.
    """
    if did_method not in AGENT_DID_METHODS:
        raise ValueError(f"Unsupported DID method: {did_method}")
    if issuer is not None:
        if not valid_issuer(issuer):
            raise ValueError(f"Invalid DID issuer namespace: {issuer!r}")
        return f"did:{did_method}:{issuer}:{uuid.uuid4()}"
    return f"did:{did_method}:{uuid.uuid4()}"


def generate_local_agent_did(did_method: str = "theprotocol") -> str:
    """A fresh DID under THIS registry's issuer (``DID_ISSUER_NAMESPACE``), two-segment when unset."""
    return generate_agent_did(did_method, issuer=registry_issuer())


def agent_did_parts(did: str):
    """(method, issuer|None, method_specific_id) — reserved second segments are never an issuer."""
    parts = (did or "").split(":")
    if len(parts) < 3 or parts[0] != "did":
        return None, None, did or ""
    method = parts[1]
    if len(parts) >= 4 and valid_issuer(parts[2]):
        return method, parts[2], ":".join(parts[3:])
    return method, None, ":".join(parts[2:])


def agent_did_issuer(did: str) -> Optional[str]:
    return agent_did_parts(did)[1]


def agent_did_suffix_shape(did: str) -> str:
    """Classify a DID's method-specific id: ``namespaced`` | ``uuid4`` | ``legacy`` | ``other``.

    Telemetry and tests only — never a gate. ``other`` covers the deterministic
    system DIDs (operators, gateways, treasuries, developer wallets, clones).
    """
    _method, issuer, rest = agent_did_parts(did)
    if issuer is not None:
        return "namespaced" if UUID4_DID_SUFFIX_RE.match(rest) else "other"
    if UUID4_DID_SUFFIX_RE.match(rest):
        return "uuid4"
    if LEGACY_DID_SUFFIX_RE.match(rest):
        return "legacy"
    return "other"


def developer_teg_did(email: str) -> str:
    """Return the canonical TEG account DID for a developer.

    This is the ONE definition of a developer's wallet identity. It is used by:
      * the verify-time wallet bootstrap (`routers/auth_secure.py`, `routers/auth.py`)
      * every developer-initiated TEG operation (`routers/teg_integration_mtls.py`)

    so the wallet that gets created on verification is exactly the wallet the
    developer later transacts with.

    History / why this exists: the bootstrap used ``did:theprotocol:{developer_id}``
    (a bare integer) while real operations used the email form below. The two never
    matched, so the bootstrap created a phantom, never-funded account — the
    long-standing "Failed to initialize TEG account" papercut. One helper removes
    the drift permanently.

    Note: the email form is the de-facto identity already deployed in the live
    transaction path. A future hardening could move to a stable, id-based DID with
    a balance migration (the "proper ID mapping" TODO in teg_integration_mtls) — but
    that requires a migration and is intentionally out of scope here.
    """
    return f"did:theprotocol:{email.replace('@', '_at_')}"


# §SECFIX D6-606 (2026-10-16): developer_teg_did carries the developer's e-mail address, and public reads listed such
# ids (GET /api/v1/teg/reputation/rankings, GET /api/v1/public/eventstore-recent). The account keeps its id (balances
# key on it); a PUBLIC answer shows an opaque one instead. The SVID subject form writes '.' as '_dot_' too: same mark.
_EMAIL_DERIVED_DID_RE = re.compile(r"did:theprotocol:[^\s\"<>/?#:,;()\[\]{}]*_at_[^\s\"<>/?#:,;()\[\]{}]*")
# V0658 (l), code-scanning #41 (py/polynomial-redos): withhold_personal_ids runs this over caller-shaped values on
# the way to a PUBLIC answer, so its quantifiers are BOUNDED, at the RFC's own limits (a local part of 64, a label of
# 63, and ten labels, which is well past any real address). An unbounded `+` on the label run backtracks across the
# group boundary on a long non-matching tail; a bound makes that budget fixed. The language this accepts is unchanged
# for every address that can exist.
_EMAIL_ADDRESS_RE = re.compile(r"[A-Za-z0-9.!#$%&*+=?^_`{|}~'-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,10}")
PUBLIC_ACCOUNT_PREFIX = "account:"
EMAIL_WITHHELD = "[address withheld]"

# V0687 87-EV: the fields of an event that once carried what a person typed about an act (or about a dispute, 87-DR), by
# the event's type. An event written since then names the audit log's row instead (services/act_words) and such a field is
# gone or holds one of ACT_CODES; an event stored before keeps its words, and a PUBLIC answer withholds them here, however
# often the event is sent again. Two of them come from a caller nobody knows yet, a frame's invitation and a payment message
# that is refused: what such a caller typed and the address they called from stay on the act's own record (87-EV2). This
# registry's event store keeps the same tables for its public stream (agentvault-event-store/src/personal_ids.py); a test on
# each side pins them.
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
# tells an event stored before in the same words. The tables are the ledger's (teg_core_service/core/event_kinds.py).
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


def is_email_derived_account_id(account_id) -> bool:
    """True for a TEG account id built from an e-mail address (developer_teg_did): no agent DID carries `_at_`."""
    return isinstance(account_id, str) and _EMAIL_DERIVED_DID_RE.fullmatch(account_id.strip()) is not None


# ─── V0687: which names sign in ──────────────────────────────────────────────
# Most rows of the table `agents` are agents: their owner holds a client id and a secret. The registry keeps some of them for itself: an organization's
# treasury (services/org_treasury), a listing's treasury and the exchange's gateway (services/exchange_service, exchange_passport). It writes those with a
# secret it discards, and what they hold moves through its own acts. The ledger has accounts that are no agents at all: its own and the developers' wallets.
_LEDGER_NAMES = frozenset({"system", "treasury", "fee_collector", "mint", "mint_authority"})   # as the ledger's own is_system_account has them
_REGISTRY_ACCOUNT_RE = re.compile(r"did:theprotocol:(?:orgtreasury-.+|org-.+-treasury|agora-gateway(?:-.+)?)")
_EXCHANGE_GATEWAY_RE = re.compile(r"did:theprotocol:agora-gateway(?:-.+)?")


def is_exchange_gateway(did) -> bool:
    """True for the exchange's gateway account, the one kept account the registry speaks for with a token of its own (security.REGISTRY_PRINCIPALS)."""
    return isinstance(did, str) and _EXCHANGE_GATEWAY_RE.fullmatch(did.strip().lower()) is not None


def is_ledger_account(account_id) -> bool:
    """True for an account of the ledger itself: its treasury, its reserve, the fee and the escrow accounts."""
    from agentvault_registry.config import settings   # at call time: almost every module imports this one
    name = account_id.strip().lower() if isinstance(account_id, str) else ""
    return (name.startswith(("teg:", "did:teg:")) or "teg_system" in name or name in _LEDGER_NAMES
            or bool(name) and name == str(getattr(settings, "TEG_SYSTEM_TREASURY_DID", "") or "").strip().lower())


def is_no_agents_name(account_id) -> bool:
    """True for an account of the ledger and for a developer's wallet (developer_teg_did): no agent has such a name."""
    name = account_id.strip().lower() if isinstance(account_id, str) else ""
    return is_ledger_account(account_id) or (name.startswith("did:theprotocol:") and "_at_" in name)


def is_registry_account(did) -> bool:
    """True for a row of `agents` the registry keeps for itself: an organization's or a listing's treasury, the exchange's gateway."""
    return isinstance(did, str) and _REGISTRY_ACCOUNT_RE.fullmatch(did.strip().lower()) is not None


def is_kept_account(did) -> bool:
    """True for an account the registry keeps itself or the ledger holds: an organization's or a listing's treasury, the exchange's gateway, an
    account of the ledger, a developer's wallet. V0688 88-LN: such a row belongs to what it serves, never to the person whose id sits in
    `creator_developer_id`: that id gives its maker no right over it (no freeze, no delete, no move between organizations, no bond, no roles),
    and it is never part of the maker's agents when the account is deleted."""
    return is_no_agents_name(did) or is_registry_account(did)


def not_a_kept_account(column):
    """The rule of `is_kept_account` as a clause of a query, for the DID column `column`: true for a name that is no kept account. A query that
    takes "the person's agents" and limits or orders them must leave the kept accounts out in SQL (a treasury that holds the most would come first
    and crowd real agents out of the limit); tests/test_kept_account_clause_v0688_db.py runs both rules over the same names."""
    from sqlalchemy import and_, func, not_, or_
    from agentvault_registry.config import settings
    name = func.lower(func.trim(column))
    own = str(getattr(settings, "TEG_SYSTEM_TREASURY_DID", "") or "").strip().lower()
    return not_(or_(name.like("teg:%"), name.like("did:teg:%"), name.like("%teg\\_system%", escape="\\"), name.in_(sorted(_LEDGER_NAMES)),
                    *([name == own] if own else []),
                    and_(name.like("did:theprotocol:%"), name.like("%\\_at\\_%", escape="\\")),
                    name.op("~")("^(?:" + _REGISTRY_ACCOUNT_RE.pattern + ")$")))


def no_sign_in(agent) -> Optional[str]:
    """Why this row of `agents` has no sign-in, in words for whoever asked, or None for an agent that has one.

    Asked wherever a row could come to speak for itself: the sign-in (crud/agent.agent_credentials_status, and with a key services/agent_sign_in),
    every request with an agent's token (security.agent_token_refusal), an owner's session token, the owner's reset and the administrator's rotation
    of its credentials, a key it would hand over, and an import that would replace it. And wherever a person names, in a call of their own, the agent
    that pays: a batch of transfers, the purchase of a pipeline template or of a flare, a bond, the fee of a listing."""
    did = getattr(agent, "did", None)
    if is_no_agents_name(did):
        return "this name is an account of the ledger, not an agent"
    if is_registry_account(did):
        return "this is an account the registry keeps itself: it has no credentials, and what it holds moves through the registry's own acts"
    if getattr(agent, "is_federated_mirror", None) is True:
        return "the home of this agent is another registry: it signs in there, and its credentials are kept there"
    return None


_MIN_STORE_KEY_LEN = 16   # the store's own floor for a usable key (agentvault-event-store/src/personal_ids.py)


def _public_account_key() -> bytes:
    """SEC-12 (2026-10-17): the key of the public account id.

    This registry's own event store shows an account in its public stream under the same `account:<16 hex>` form, keyed
    with the store's internal key (agentvault-event-store/src/personal_ids.py). This registry presents that very key on
    every event it writes to its store (event_emitter.own_store_key: a frame's template gives the registry's
    EVENT_STORE_API_KEY and the store's INTERNAL_API_KEY one value), so it keys its own public id with it too, and an
    account shows one id on the registry's public reads and in the store's public stream. No secret is shared that was
    not shared already, and an HMAC answer reveals nothing of its key. A registry without a usable store key keeps its
    API_KEY_SECRET (its public ids then differ from the store's). The id changes with the key: when the store's key is
    rotated, both move to the new one as each takes it."""
    from agentvault_registry.event_emitter import own_store_key

    store_key = str(own_store_key() or "")
    if len(store_key) >= _MIN_STORE_KEY_LEN:
        return store_key.encode()
    from agentvault_registry.config import settings

    return str(getattr(settings, "API_KEY_SECRET", "") or "").encode()


def public_account_id(account_id: str) -> str:
    """The id a PUBLIC answer shows for an account whose id is built from an e-mail address: `account:<16 hex>`, an
    HMAC-SHA256 under the key of _public_account_key (the one this registry's event store keys its own with), stable
    here, which nobody can turn back into the address or test a guessed address against (a plain hash of an address
    can). Not resolvable and not a DID, on purpose."""
    import hashlib
    import hmac

    mac = hmac.new(_public_account_key(), b"public-account-id\x00" + account_id.strip().encode(),
                   hashlib.sha256).hexdigest()
    return f"{PUBLIC_ACCOUNT_PREFIX}{mac[:16]}"


def withhold_personal_ids(value):
    """A copy of a JSON value fit for a PUBLIC answer: every e-mail-derived account id becomes its public_account_id and
    every e-mail address is withheld, in values and in keys, at any depth. The stored value is never changed.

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
