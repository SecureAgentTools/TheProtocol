"""V0687 87-EV: what the event of a balance change says moved the units.

The journal tags every change with what moved the units (`entry_type`, 48 characters). Five movers build that tag from the
reason their caller gives, and a person may have typed it. The journal and the transaction keep it as it was given; the event
(`LedgerBalanceChanged`, whose `kind` every reader of the public stream sees) says one of the codes below, and `<mover>other`
for any other reason. A reason that names an id behind its code (`allocation:<id>`) is told as the code.

The registry (identifiers.py) and the event store (personal_ids.py) keep the same three tables for the events written before
V0687. The registry's tests/test_event_words_v0687.py compares them and holds every reason that its own code gives against
them, so a new reason is added on all three sides.
"""

# what this service names by itself. The event store compares the first four word for word: they alone change the supply.
KINDS = frozenset({
    "mint", "dispute_comp", "slash", "burn",
    "transfer", "reward_claim", "stake_lock", "stake_unlock", "bridge_lock", "bridge_unlock",
    "cross_teg_credit", "cross_teg_lock_async", "cross_teg_refund", "cross_teg_reverse",
    "cross_teg_escrow_lock", "cross_teg_escrow_release", "cross_teg_escrow_compensate",
    "escrow_negative_lock_clamp", "escrow_reconcile_release", "mixed", "unknown"})
# the movers that add their caller's reason, the longer name before the one it begins with
MOVERS = ("treasury_rcv_", "treasury_", "fee_dist_", "reward_", "exchange_")
# the reasons that programs give, then the ones that only the Treasury page offers, then the exchange's
REASONS = frozenset({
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


def event_kind(entry_type: str) -> str:
    """What the event says for a journal tag: the tag when it is one of ours, else the mover it names and `other`."""
    if entry_type in KINDS:
        return entry_type
    mover = next((m for m in MOVERS if entry_type.startswith(m)), "")
    reason = entry_type[len(mover):].split(":", 1)[0]
    return mover + (reason if mover and reason in REASONS else "other")
