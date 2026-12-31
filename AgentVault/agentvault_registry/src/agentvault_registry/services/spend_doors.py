"""89-LH: every place that takes units from an agent, with the gate it asks or the reason why it asks none.

`tests/test_spend_doors_89lh.py` walks the source for what takes units (an escrow deposit, the ledger's transfer and receive
paths, an exchange move out of an account, the FX router's forward) and fails for a place that is not listed here, for a row
whose place is gone, and for an "asks" row whose named function does not call the gate. A new mover gets its row here: who it
asks, or one sentence that says why an owner's limits do not reach it.
"""
from __future__ import annotations

from typing import Dict, Tuple, Union

Place = Tuple[str, str]   # (module under agentvault_registry, function)


class Asks(tuple):
    """The functions, as "module:function", that call the gate for this place."""

    def __new__(cls, *askers: str):
        return super().__new__(cls, askers)


# the reasons that stand on more than one row
_PUT_BACK = "puts a payout that was not sent back into escrow: the settlement of a commitment"
_COLLATERAL = "a stake or a bond is collateral the agent gets back: locking is not spending (the agent page says so)"
_ROUTER = "the FX router forwards what a transfer that passed the gate delivered to it"
_UNMOUNTED = "its router is not mounted"
_RULING = "carries out a ruling or an enforcement act: not the agent's own payment"
_REGISTRY_OWN = "moves units of accounts the registry itself keeps"
_ORG_TREASURY = "an organization's treasury, moved by its administrators: not an agent's own payment"
_ADMITTED = "finishes the deposit of a commitment that passed the gate when it was placed"

_TEG = "routers/teg_integration.py"
_EXCHANGE = "services/exchange_service.py"
_TRANSFER = Asks(f"{_TEG}:_teg_transfer_run")
_CROSS = Asks(f"{_TEG}:_cross_registry_transfer_run")
# a loopback send through this registry's own routes: the rail it reaches asks
_ROUTES = Asks(f"{_TEG}:_teg_transfer_run", f"{_TEG}:_cross_registry_transfer_run")
_SETTLEMENT = "pays what asked the gate when it was authorized (the registry's own settlement marker)"
_AFTER = "a step of a swap or a route that the cross-registry send asked for before it began"
_NAMES = "names the route a send will take; sends nothing itself"

DOORS: Dict[Place, Union[Asks, str]] = {
    # ── asked ──────────────────────────────────────────────────────────────────
    (_TEG, "_teg_transfer_run"): _TRANSFER,
    (_TEG, "_flush"): _TRANSFER,                                   # the bulk lane under the transfer route
    ("services/teg_stream_proxy.py", "_process_batch"): _TRANSFER,  # the stream lane under the transfer route
    ("routers/teg_transactions.py", "_run_batch_transfers"): _TRANSFER,
    (_TEG, "transfer_teg_to_system"): Asks(f"{_TEG}:transfer_teg_to_system"),
    ("routers/contract_templates.py", "purchase_template"): Asks("routers/contract_templates.py:purchase_template"),
    ("routers/contracts.py", "_do_accept"): Asks("routers/contracts_v2.py:mint_contract",   # the amount, when the offer is made
                                                 "routers/contracts.py:_do_accept"),       # the receiver, at the accept
    ("routers/contracts_v2.py", "accept_as"): Asks("routers/contracts_v2.py:mint_contract", "routers/contracts_v2.py:accept_as"),
    # 91-CH3: a raise is asked at the client's own signature, proposing or signing, for the contract's new total
    ("services/contract_change.py", "sign"): Asks("routers/contracts_v2.py:_terms_gate"),
    ("routers/guild.py", "_post_order"): Asks("routers/guild.py:_post_order", "routers/guild.py:_award_bid"),
    ("routers/guild.py", "_raise_order"): Asks("routers/guild.py:_raise_order"),   # 91-BD: units added to an open order
    ("services/agent_cicd_service.py", "_pay_for_template"): Asks("services/agent_cicd_service.py:purchase_template"),
    ("services/workflow_templates.py", "deposit"): Asks("services/workflow_templates.py:spend_check"),
    (_EXCHANGE, "place_order"): Asks("routers/exchange.py:place_order"),
    (_EXCHANGE, "ipo_buy"): Asks("routers/exchange.py:ipo_buy"),
    (_EXCHANGE, "_settle_listing_fee"): Asks(f"{_EXCHANGE}:create_listing"),
    ("routers/flare_shop.py", "_charge_buyer"): Asks("routers/flare_shop.py:purchase_flare"),
    (_TEG, "_two_phase_send"): _CROSS,                            # the send itself: the cross-registry route asks, then calls it
    ("routers/exchange.py", "passport_place_order"): _ROUTES,      # the funding send is what leaves; a refusal cancels the order
    ("mcp/tools_agent.py", "smart_send_tool"): _ROUTES,
    ("mcp/tools_agent.py", "transfer_tokens"): _ROUTES,
    ("background_tasks/canary_runner.py", "_fire_transfer"): _ROUTES,
    ("routers/agent_mtls.py", "_fire_probe_core"): _ROUTES,
    ("routers/admin_api_test.py", "_setup_reputation"): _ROUTES,
    ("routers/admin_api_test.py", "test_endpoint"): _ROUTES,
    (_EXCHANGE, "_send_one"): _ROUTES,                             # a gateway sends the buyer's credit home, as any agent sends
    (_EXCHANGE, "_send_group"): _ROUTES,

    # ── not asked, and why ─────────────────────────────────────────────────────
    (_TEG, "ledger_move_outcome"): "asks the ledger what became of a move sent under an id; it takes no units",
    (_EXCHANGE, "sweep_funding_orders"): _ADMITTED,
    (_EXCHANGE, "sweep_funding_ipo"): _ADMITTED,
    ("routers/a2a_payment.py", "_settle_via_transfer"): _SETTLEMENT,
    (_TEG, "_fx_teg_move"): _AFTER,
    (_TEG, "_fx_route_1to1_2pc"): _AFTER,
    ("services/smart_transfer.py", "derive_route"): _NAMES,
    (_TEG, "stake_tokens_proxy"): _COLLATERAL,
    ("teg_client.py", "lock_tokens"): _COLLATERAL,
    ("routers/guild.py", "place_bid"): _COLLATERAL,
    ("routers/guild.py", "guild_cross_registry_proxy"): _COLLATERAL,
    ("services/reputation_bond.py", "deposit"): _COLLATERAL,
    ("routers/guild.py", "_verify"): _PUT_BACK,
    ("routers/guild.py", "_dispute_payout"): _PUT_BACK,
    ("services/contract_settlement.py", "drive_release"): _PUT_BACK,
    ("services/held_payout.py", "_not_paid"): _PUT_BACK,
    ("services/held_release.py", "_not_paid"): _PUT_BACK,
    ("services/escrow.py", "escrow_deposit"): "the deposit itself: each caller is a place of its own here",
    ("services/guild_escrow.py", "escrow_deposit"): "the Guild's name for the deposit: each caller is a place of its own here",
    (_TEG, "_fx_route_local_egress"): _ROUTER,
    (_TEG, "_fx_route_hop_execute_inner"): _ROUTER,
    ("background_tasks/fx_router_keeper.py", "_finish_unknown_egress"): _ROUTER,
    ("background_tasks/fx_router_keeper.py", "_deliver_one"): _ROUTER,
    ("routers/teg_integration_jwt_svid.py", "transfer_teg_tokens"): _UNMOUNTED,
    ("routers/teg_integration_jwt_svid.py", "transfer_teg_to_system"): _UNMOUNTED,
    ("routers/teg_integration_mtls.py", "transfer_teg_tokens"): _UNMOUNTED,
    ("routers/teg_integration_mtls.py", "transfer_teg_to_system"): _UNMOUNTED,
    ("routers/teg_integration_oauth.py", "transfer_teg_tokens"): _UNMOUNTED,
    (_TEG, "return_to_treasury"): "an administrator returns units to the treasury",
    ("routers/account_deletion.py", "_teg_drain_to_treasury"): "the account's deletion empties it",
    ("crud/crud_disputes.py", "_process_local_compensation"): _RULING,
    ("services/slash_order.py", "move_to_treasury"): _RULING,
    ("background_tasks/forfeiture_retry.py", "_drain"): _RULING,
    ("background_tasks/canary_rebalancer.py", "_sweep_to_treasury"): _REGISTRY_OWN,
    ("background_tasks/showcase_visitor_sweeper.py", "_clawback"): _REGISTRY_OWN,
    ("services/exchange_passport.py", "sweep_foreign_funding"): _REGISTRY_OWN,
    ("services/org_treasury.py", "_two_leg_move"): _ORG_TREASURY,
    (_EXCHANGE, "treasury_move"): _ORG_TREASURY,
    (_EXCHANGE, "process_dividends"): _ORG_TREASURY,
}

# A call of the gate, or a Guild post, that hands no request on: no permit presented by a caller can reach it, and the reason
# why that is right stands here (the same test walks for these calls).
NO_REQUEST: Dict[Place, str] = {
    ("routers/flare_shop.py", "purchase_flare"): "a developer's own door: no agent signs in there, so no permit is presented",
    ("services/agent_cicd_service.py", "purchase_template"): "a developer's own door: no agent signs in there",
    (_EXCHANGE, "create_listing"): "the listing fee at a developer's own door: no agent signs in there",
    (_EXCHANGE, "admit"): "a stop order firing by the server itself: nobody presents anything",
    ("routers/organizations.py", "_post_as_the_member"): "a member posts for the organization's treasury with their own sign-in",
    ("routers/org_commission.py", "_post_as_the_agent"): "the organization's agent door reads its own permit; the treasury posts",
    ("services/backlog.py", "schedule"): "the organization's treasury posts, and the gate does not ask a treasury",
}
