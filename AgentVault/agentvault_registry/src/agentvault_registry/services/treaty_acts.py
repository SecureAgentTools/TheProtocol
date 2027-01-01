"""V0686 86-AG (the first commit, which 86-TX builds on): the four acts a treaty can carry, each behind its own switch.

A treaty with a partner root (services/partner_treaty.py) lets a frame of that root reach this registry's federation lane for a short route list
(core/mtls_auth.PARTNER_FEDERATION_ROUTES: the licence reads, the registry card, the FX ledger read) and, beyond it, for the routes of the acts
this module's switches have opened. One act, one switch:

    act            switch                      what the act is
    guild          TREATY_GUILD_MODE           Guild work across the two networks
    contracts      TREATY_CONTRACTS_MODE       contracts across the two networks
    a2a            TREATY_A2A_MODE             A2A payments across the two networks
    audit_grants   TREATY_AUDIT_GRANTS_MODE    an audit grant to an auditor whose home is a frame of the partner root

Values (read from the environment at every call, never cached, so a switch moves with the next request after the registry is recreated):
    off      the act is closed: nothing new starts, the act's routes are not on the partner list, and what is open WAITS where it is (it is not
             refunded or revoked: a registry recreated without the variable must not end work by itself). Unset, empty or unknown reads off.
    closing  no new act starts; the act's routes stay on the partner list and an act in flight is served to its end.
    on       new acts start, and the act's routes are on the partner list.

Two questions, so that no caller spells the matrix itself:
    may_start(act, treaty_state)   a new act may start: the switch is `on` and the treaty is `active`;
    is_served(act, treaty_state)   an act already open is served: the switch is `on` or `closing` and the treaty is `active` or `draining`.
The treaty's state is the one federation_licence.treaty_state_of gives for the partner root's opt-in row (a frame's verdict maps to it with
state_of_verdict). A treaty that is `severed` (or unknown: None) answers False to both.

THE ROUTE LIST: ACT_ROUTES gives each act the (method, path pattern) pairs a partner may call while the act's switch is `on` or `closing`.
A pattern is a regular expression that must match the WHOLE path (re.fullmatch on the path without its query and its trailing slash): a path that
only begins like an allowed one is refused. The method is exact (a HEAD is not a GET here). An act adds its routes by adding them to this table.

OPEN ITEMS HOLD OFF THE TREATY'S EARLY END, WHATEVER THE SWITCH SAYS. A draining treaty severs early (partner_treaty.sever_due) when nothing it
has started is still open. OPEN_ITEM_COUNTERS gives each act the function that counts what it still holds toward a root's frames (live audit
grants, open reservations); open_item_counts runs the counter of EVERY act and returns {act: count, or None when the count could not be read}.
The switch decides only about NEW things: an act that is `off` still has what it started, that waits (see `off` above), and a treaty in wind-down
must not end after a few minutes while a promised payment or a paused grant is still open. A count that could not be read is None, which never
severs early.
"""
from __future__ import annotations

import importlib
import logging
import os
import re
from typing import Any, Collection, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

GUILD, CONTRACTS, A2A, AUDIT_GRANTS = "guild", "contracts", "a2a", "audit_grants"
ACTS: Tuple[str, ...] = (GUILD, CONTRACTS, A2A, AUDIT_GRANTS)
# 90-HS: a plain send, whose room is reserved like an act's. It is no act: no switch, no line of its own among the acts, and nothing
# is promised ahead of the send itself. It is served while the treaty is active or draining.
SEND = "send"
SWITCH_ENV: Dict[str, str] = {
    GUILD: "TREATY_GUILD_MODE",
    CONTRACTS: "TREATY_CONTRACTS_MODE",
    A2A: "TREATY_A2A_MODE",
    AUDIT_GRANTS: "TREATY_AUDIT_GRANTS_MODE",
}
ACT_LABELS: Dict[str, str] = {
    GUILD: "Guild work",
    CONTRACTS: "contracts",
    A2A: "A2A payments",
    AUDIT_GRANTS: "audit grants",
    SEND: "plain sends",
}
# V0687 87-TG: whose units a payout of the act sends. True: this registry's escrow took them in when the work was posted or accepted and pays it
# from there, so no wallet is asked whether it holds them. False: the payer's own (an A2A authorization locks no units).
UNITS_IN_ESCROW: Dict[str, bool] = {GUILD: True, CONTRACTS: True, A2A: False, SEND: False}

OFF, CLOSING, ON = "off", "closing", "on"
MODES: Tuple[str, ...] = (OFF, CLOSING, ON)

# treaty states, the values federation_licence.treaty_state_of gives (kept here as text so this module imports nothing heavy)
ACTIVE, DRAINING, SEVERED = "active", "draining", "severed"


def mode(act: str) -> str:
    """The switch of `act`: off, closing or on. Unset, empty, unknown (and an unknown act) read `off`."""
    name = SWITCH_ENV.get(act)
    if name is None:
        return OFF
    value = (os.getenv(name) or "").strip().lower()
    return value if value in MODES else OFF


def is_or_are(act: str) -> str:
    """The verb that follows the act's label in a sentence: "Guild work is", "A2A payments are"."""
    return "is" if act == GUILD else "are"


def units_in_escrow(act: str) -> bool:
    """Are the units of this act's payouts in this registry's escrow? (UNITS_IN_ESCROW: the acts that pay.)"""
    return UNITS_IN_ESCROW[act]


def may_start(act: str, treaty_state: Optional[str]) -> bool:
    """May a NEW act of this kind start with a party homed on a frame of the partner root: the switch is `on` and the treaty is `active`."""
    return mode(act) == ON and treaty_state == ACTIVE


def is_served(act: str, treaty_state: Optional[str]) -> bool:
    """Is an act that is ALREADY open served: the switch is `on` or `closing` and the treaty is `active` or `draining`."""
    return (act == SEND or mode(act) in (ON, CLOSING)) and treaty_state in (ACTIVE, DRAINING)


def state_of_verdict(verdict: Optional[str]) -> Optional[str]:
    """The treaty state a partner frame's licence verdict stands for: `partner` is active, `draining` is draining, anything else None."""
    v = (verdict or "").strip().lower()
    return {"partner": ACTIVE, "draining": DRAINING}.get(v)


def audit_lane_open(row_type: Optional[str], verdict: Optional[str]) -> bool:
    """May a frame of a partner root present itself on the audit passport lane: its row is the partner's own (typed `partner`), its verdict reads
    `partner` or `draining`, and the audit switch is `on` or `closing` (is_served). Every other lane keeps its refusal."""
    return str(row_type or "").strip().lower() == "partner" and is_served(AUDIT_GRANTS, state_of_verdict(verdict))


def open_acts() -> Tuple[str, ...]:
    """The acts whose switch is `on` or `closing`, in ACTS order: the ones whose routes are on the partner list."""
    return tuple(a for a in ACTS if mode(a) in (ON, CLOSING))


# -- the partner's route list -------------------------------------------------------------------------------------------------------------

# act -> ((METHOD, path pattern), ...). A pattern matches the whole path. Paths are written without a trailing slash.
_ORDER = r"/api/v1/federation/guild/orders/gwo_[0-9a-f]{24}"     # an order's id, as routers/guild.new_order_id makes it
ACT_ROUTES: Dict[str, Tuple[Tuple[str, str], ...]] = {
    # V0687 87-TG: what a worker's home asks of the registry an order is posted on, and what that registry sends to the worker's home.
    # Collateral stays inside one network: its route (/api/v1/federation/guild/stake) is on no list.
    GUILD: (
        ("GET", r"/api/v1/federation/guild/board"),
        ("GET", _ORDER),
        ("POST", _ORDER + "/bid"),
        ("POST", _ORDER + "/submit"),
        ("POST", _ORDER + "/words/withdraw"),                   # 92-CN: what a deleted account's agent wrote there
        ("POST", _ORDER + "/changes/stays"),                    # V0691 91-CH: the worker's answer to a round
        ("POST", _ORDER + "/give-back"),                        # V0691 91-CH2: the worker gives the work back
        ("POST", _ORDER + "/dispute/let-go"),                   # V0691 91-CH2: the worker lets a dispute go
        ("POST", _ORDER + "/proposals"),                        # V0691 91-CH2: the worker proposes a split, signs, declines, takes back
        ("POST", _ORDER + r"/proposals/[1-9][0-9]{0,5}/sign"),
        ("POST", _ORDER + r"/proposals/[1-9][0-9]{0,5}/decline"),
        ("POST", _ORDER + r"/proposals/[1-9][0-9]{0,5}/take-back"),
        ("GET", r"/api/v1/federation/contract-courier"),        # and whether the worker's registry takes a round at all
        ("GET", r"/api/v1/federation/guild/credential-pubkey"),
        ("POST", r"/api/v1/federation/guild/work-credential"),
        ("POST", r"/api/v1/federation/guild/notice"),
    ),
    # V0688 87-TC: the four calls the two registries of a contract make on each other (routers/contract_federation): the home's offers are
    # asked for with the first, a replica's truth is read with the next two, and the provider's acts reach the home through the last. The
    # contract's own routes for people and agents are no federation route and are on no list.
    CONTRACTS: (
        ("GET", r"/api/v1/federation/contract-courier"),
        ("GET", r"/api/v1/federation/contract-digest"),
        ("GET", r"/api/v1/federation/contracts-for-peer"),
        ("POST", r"/api/v1/federation/contract-command"),
    ),
    # 92-CN point 7: the payer's registry tells the payee's home that a payment its agent took up ran out
    A2A: (("POST", r"/api/v1/federation/a2a/payee-notice"),),
    AUDIT_GRANTS: (
        ("POST", r"/api/v1/federation/audit-read"),
    ),
}

_COMPILED: Dict[str, Tuple[Tuple[str, "re.Pattern[str]"], ...]] = {
    act: tuple((method.upper(), re.compile(pattern)) for method, pattern in routes) for act, routes in ACT_ROUTES.items()
}


def route_act(method: str, path: str) -> Optional[str]:
    """The act whose route (method, path) is, while that act's switch is `on` or `closing`; None when the route belongs to no open act. `path` is
    the request path (a query and a trailing slash are dropped)."""
    m = str(method or "").upper()
    p = "/" + str(path or "").split("?", 1)[0].strip("/")
    for act in ACTS:
        if mode(act) not in (ON, CLOSING):
            continue
        for route_method, pattern in _COMPILED.get(act, ()):
            if route_method == m and pattern.fullmatch(p):
                return act
    return None


# -- what an act still holds toward a root ------------------------------------------------------------------------------------------------

# act -> "module:function". The function is `async def f(db, frame_domains) -> int`: how many items of the act still hold toward the frames
# (trust domains) of one partner root. Resolved at the call, so an act's module is imported when its items are counted.
OPEN_ITEM_COUNTERS: Dict[str, str] = {
    GUILD: "agentvault_registry.services.cross_root_reservations:count_open_guild",
    CONTRACTS: "agentvault_registry.services.cross_root_reservations:count_open_contracts",
    A2A: "agentvault_registry.services.cross_root_reservations:count_open_a2a",
    AUDIT_GRANTS: "agentvault_registry.services.audit_grants:count_live_for_frames",
}


def _resolve(dotted: str) -> Any:
    module, _, attr = dotted.partition(":")
    return getattr(importlib.import_module(module), attr)


async def open_item_counts(db: Any, frame_domains: Collection[str]) -> Dict[str, Optional[int]]:
    """{act: count} for every act that has a counter, whatever its switch says (the switch decides only about new things): what it still holds
    toward `frame_domains`. A counter that raises (or answers something that is no count) gives None for its act and is logged: an unreadable
    count never severs early."""
    out: Dict[str, Optional[int]] = {}
    for act in ACTS:
        dotted = OPEN_ITEM_COUNTERS.get(act)
        if not dotted:
            continue
        try:
            n = await _resolve(dotted)(db, frozenset(frame_domains))
            out[act] = int(n) if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None
        except Exception as exc:  # noqa: BLE001 - reported, and counted as unreadable
            logger.warning("[treaty-acts] the open %s could not be counted: %s", ACT_LABELS.get(act, act), type(exc).__name__)
            out[act] = None
    return out


def scope_sentence() -> str:
    """The part of the partner-scope refusal that names what a partner may call: the fixed list, and the acts whose switch is `on` or `closing`
    and that have a route (an act with no route yet opens nothing a partner can call)."""
    base = "the licence reads, the registry card and its picture, and the FX ledger read"
    acts = tuple(a for a in open_acts() if ACT_ROUTES.get(a))      # an act whose switch is on but that has no route yet opens nothing to name
    if not acts:
        return base
    return base + ", and the routes of " + ", ".join(ACT_LABELS[a] for a in acts)


__all__ = ["GUILD", "CONTRACTS", "A2A", "AUDIT_GRANTS", "ACTS", "SWITCH_ENV", "ACT_LABELS", "UNITS_IN_ESCROW", "OFF", "CLOSING", "ON", "MODES",
           "mode", "is_or_are", "units_in_escrow", "may_start", "is_served", "state_of_verdict", "open_acts", "ACT_ROUTES", "route_act",
           "OPEN_ITEM_COUNTERS", "open_item_counts", "scope_sentence"]
