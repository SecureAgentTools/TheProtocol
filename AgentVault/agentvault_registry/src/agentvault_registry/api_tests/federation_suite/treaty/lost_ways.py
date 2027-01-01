"""89-VL: the ways that move units between two registries, and the places in the code each one goes out from.

A lost answer is tried way by way: the act, the answer dropped on the line between the two registries, the same press again,
and the units counted on both sides. This list says what "way by way" means. tests/test_treaty_lost_ways_89vl.py reads the
source and turns red when a place that sends units to another registry, or a TEG route that moves them, is not here.

A way is something a person, an agent or a scheduled job does. Its legs are what one side asks of the other: the answer of a
leg is what gets lost. Stdlib only: the lane and the offline tests read this without the registry's dependencies.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class Way:
    key: str
    words: str                # what is done
    legs: Tuple[str, ...]     # paths after /api/v1/, without their ids
    never: str = ""           # why this test never drives it ("" where it is meant to be driven)


SEND_LEGS = ("cross-teg/transfer", "cross-teg/prepare", "cross-teg/commit", "cross-teg/abort", "cross-teg/accept")
SWAP_LEGS = ("admin/fx/move",)     # a payment across a treaty changes the unit: its second leg runs on the partner's TEG

# A route a partner may POST to that moves nothing, so no way has a lost answer to try on it
ASKS = ("admin/fx/move/outcome",)   # 91-SI: what became of one's own leg (a POST for its body)

WAYS: Tuple[Way, ...] = (
    Way("send", "an agent sends units to an agent of the other registry", SEND_LEGS + SWAP_LEGS),
    Way("send_later", "the same, settled later by the event worker, with its refunds",
        ("cross-teg/lock-async", "cross-teg/credit-async", "cross-teg/credit-async-bulk", "cross-teg/reverse-async",
         "cross-teg/refund-async"),
        never="could not be driven: no two networks share a unit (it runs only between two frames of one unit in two trust "
              "domains; a frame and its operator settle in two phases)"),
    Way("send_given_back", "an administrator has the units of an unconfirmed send given back",     # 90-MU point 6: the send first
        SEND_LEGS + ("cross-teg/record", "cross-teg/never")),
    Way("smart_send", "a send whose route the registry picks", SEND_LEGS + SWAP_LEGS),
    Way("a2a_payment", "an authorised payment between two agents is settled", SEND_LEGS + SWAP_LEGS),
    Way("order_payout", "a work order is verified and its worker on the other registry is paid", SEND_LEGS + SWAP_LEGS),
    Way("order_dispute_payout", "a ruled work order is paid out as ruled", SEND_LEGS + SWAP_LEGS,
        never="no route leads to it any more: a ruling pays the split in one call, and only an order of an earlier release can "
              "stand in `resolved`, where this press starts"),
    Way("contract_milestone", "a contract's milestone is paid to a worker of the other registry", SEND_LEGS + SWAP_LEGS),
    Way("treaty_order", "a work order is paid across a treaty", SWAP_LEGS),
    Way("treaty_contract", "a contract's milestone is paid across a treaty", SWAP_LEGS),
    Way("treaty_room", "room is held at the partner for a payment still to come, and given back",
        ("admin/fx/reservation", "admin/fx/reservations")),
    Way("dispute_settlement", "a ruled dispute takes units from a defendant of the other registry",
        ("federation/disputes/slash-request", "federation/disputes/slash-confirmation")),
    Way("fx_swap", "units of one currency are changed into another, and the reserve keeper's own moves", SWAP_LEGS),
    Way("order_stake", "a bid's stake is held or released at the bidder's home", ("federation/guild/stake",),
        never="collateral stays inside one network: the route is on no treaty list, so the partner is never asked"),
    Way("fx_route", "a payment reaches a third currency through a reserve frame", ("teg/fx/route-hop",),
        never="it needs a third registry with a reserve; this lane stands between two"),
    Way("treasury_fund", "an administrator funds the other registry's treasury", ("cross-teg/treasury-fund",),
        never="it moves a registry's own treasury units one way, and a run could not put them back"),
    Way("fiat_routed", "a purchase paid to a payment provider is settled at an operator", ("federation/routed-settle-callback",),
        never="it needs a purchase paid through a payment provider, which the sandbox has none of"),
)

_R = "routers/"
_B = "background_tasks/"
_S = "services/"
_T = "teg:"

# (file, function) -> the way it sends. "<module>" is a file's own constant.
SENDERS: Dict[Tuple[str, str], str] = {
    (_R + "teg_integration.py", "cross_registry_transfer"): "send",
    (_R + "teg_integration.py", "_cross_registry_transfer_run"): "send",
    (_R + "teg_integration.py", "_two_phase_send"): "send",      # the send itself, called by the two above (89-NE)
    (_R + "agent_mtls.py", "_fire_probe_core"): "send",          # the administrator's mTLS probe sends by the same route
    (_T + "api/cross_teg_router.py", "initiate_cross_teg_transfer"): "send",
    (_T + "core/cross_teg/client.py", "initiate_transfer"): "send",
    (_T + "core/cross_teg/client.py", "accept_transfer"): "send",
    (_T + "core/cross_teg/client.py", "prepare_transfer"): "send",
    (_T + "core/cross_teg/client.py", "commit_transfer"): "send",
    (_T + "core/cross_teg/client.py", "abort_transfer"): "send",
    (_T + "core/cross_teg/client.py", "refuse_transfer"): "send_given_back",      # asks whether a send will ever be credited (90-HS)
    (_T + "api/cross_teg_router.py", "lock_async"): "send_later",
    (_B + "reactor_cross_frame_initiated.py", "handle_event"): "send_later",
    (_B + "reactor_cross_frame_initiated.py", "_flush"): "send_later",
    (_B + "reactor_cross_frame_refunded.py", "handle_event"): "send_later",
    (_B + "saga_timeout_checker.py", "_refund_one_cross_frame_row"): "send_later",
    (_S + "smart_transfer.py", "<module>"): "smart_send",
    (_S + "smart_transfer.py", "derive_route"): "smart_send",
    (_R + "a2a_payment.py", "_settle_via_transfer"): "a2a_payment",
    (_R + "guild.py", "_verify"): "order_payout",
    (_R + "org_commission.py", "send"): "order_payout",
    (_R + "guild.py", "_dispute_payout"): "order_dispute_payout",
    (_S + "contract_settlement.py", "drive_release"): "contract_milestone",
    (_S + "guild_cross_root.py", "pay"): "treaty_order",
    (_S + "contract_cross_root.py", "pay_milestone"): "treaty_contract",
    (_S + "cross_root_reservations.py", "reserve"): "treaty_room",
    (_S + "cross_root_reservations.py", "credit_of_swap"): "treaty_room",
    (_S + "cross_root_reservations.py", "_tell"): "treaty_room",
    (_S + "cross_root_reservations.py", "_give_back"): "treaty_room",
    (_S + "cross_root_reservations.py", "for_send"): "treaty_room",      # room for a plain send, before its first leg (90-HS)
    ("crud/crud_disputes.py", "_process_cross_registry_compensation"): "dispute_settlement",
    (_R + "guild.py", "_notify_home_stake"): "order_stake",
    (_R + "teg_integration.py", "_fx_cross_currency_swap"): "fx_swap",
    (_R + "teg_integration.py", "_fx_teg_move"): "fx_swap",
    (_R + "teg_integration.py", "_fx_move_until_known"): "fx_swap",
    (_R + "teg_integration.py", "_swap"): "fx_swap",
    (_B + "fx_reserve_keeper.py", "_cycle_once"): "fx_swap",
    (_B + "fx_router_keeper.py", "_manage_liquidity"): "fx_swap",
    (_B + "fx_router_keeper.py", "_deliver_one"): "fx_route",
    (_B + "fx_router_keeper.py", "_process_dead_letters"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_delegate"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_ask_again"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_1to1_2pc"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_gateway_refusal"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_hop_execute_inner"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_origin"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_origin_reserve"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_refund_to_origin"): "fx_route",
    (_R + "teg_integration.py", "_fx_route_sweep"): "fx_route",
    (_T + "core/cross_teg/client.py", "treasury_fund"): "treasury_fund",
    (_R + "fiat_onramp.py", "_post_operator_callback"): "fiat_routed",
}

# A place the scan finds that sends no units, and why.
NOT_A_WAY: Dict[Tuple[str, str], str] = {
    (_R + "admin_api_test.py", "test_endpoint"): "the API tester's own calls, with subjects that do not exist",
    (_S + "fx_held_close.py", "read_teg_leg"): "it reads what became of a swap's leg",
    (_S + "cross_root_reservations.py", "<module>"): "the paths the room is asked at, used by the places named above",
    (_T + "core/fx_peers.py", "<module>"): "the TEG's list of routes a partner may ask; the test reads it",
    (_T + "api/v1/endpoints_treasury.py", "fx_move"): "the TEG's own route that makes the move: the side that is asked",
    (_S + "agent_home_routes.py", "<module>"): "a list of routes and who may ask them",
    (_T + "core/funds_hold.py", "<module>"): "a list of routes a funds hold reads",
    (_T + "core/ledger_gate.py", "<module>"): "the TEG's list of routes that move units; the test reads it",
    (_T + "core/suspension.py", "<module>"): "a list of routes a suspension reads",
}


def way(key: str) -> Way:
    return next(w for w in WAYS if w.key == key)
