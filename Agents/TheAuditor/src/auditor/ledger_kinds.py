"""V0687 87-EV: the breakdown of the settlement position names what moved the units by the ledger's own codes.

The breakdown (main.TRANSIT_KIND_SQL) counts the ledger's events by their `kind`, over the whole history, and everything this
auditor answers is public. Five movers of the ledger build that kind from the reason their caller gives, which a person may have
typed. Since V0687 the ledger's event says one of the codes below, and `<mover>other` for any other reason; an event stored
before keeps what it said. Here both are told in the same words, also where this auditor's own history holds an earlier answer.

The tables are the ledger's (teg_core_service/core/event_kinds.py). The event store keeps the same ones for its public stream
(agentvault-event-store/src/personal_ids.py), and tests/test_breakdown_names_codes_v0687.py compares these with those.
"""
from __future__ import annotations

from typing import Any, Dict, List

SETTLEMENT = "transfer_settlement"      # this auditor's own line: the moves without a tag, and what balances the breakdown

LEDGER_KINDS = frozenset({
    "mint", "dispute_comp", "slash", "burn",
    "transfer", "reward_claim", "stake_lock", "stake_unlock", "bridge_lock", "bridge_unlock",
    "cross_teg_credit", "cross_teg_lock_async", "cross_teg_refund", "cross_teg_reverse",
    "cross_teg_escrow_lock", "cross_teg_escrow_release", "cross_teg_escrow_compensate",
    "escrow_negative_lock_clamp", "escrow_reconcile_release", "mixed", "unknown"})
# the movers that add their caller's reason, the longer name before the one it begins with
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


def ledger_kind(kind: Any) -> str:
    """The kind of a ledger event as the ledger names it since V0687: one of its codes, or the mover and `other`."""
    if not isinstance(kind, str):
        return "other"
    if kind in LEDGER_KINDS:
        return kind
    mover = next((m for m in LEDGER_MOVERS if kind.startswith(m)), "")
    reason = kind[len(mover):].split(":", 1)[0]
    return mover + (reason if mover and reason in LEDGER_REASONS else "other")


def breakdown(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows of a breakdown ({kind, events, net_to_balances}) with one row for each code: what the kinds of one code moved is
    added up, so the sum of the breakdown stays what it was. The lowest net comes first, as the query sorts them."""
    told = [(r["kind"] if r["kind"] == SETTLEMENT else ledger_kind(r["kind"]), r) for r in rows]
    if all(kind == r["kind"] for kind, r in told):
        return rows
    out: Dict[str, Dict[str, Any]] = {}
    for kind, r in told:
        row = out.setdefault(kind, {"kind": kind, "events": None, "net_to_balances": 0.0})
        if r["events"] is not None:             # the balancing line counts no events
            row["events"] = (row["events"] or 0) + r["events"]
        row["net_to_balances"] = round(row["net_to_balances"] + r["net_to_balances"], 2)
    return sorted(out.values(), key=lambda row: row["net_to_balances"])
