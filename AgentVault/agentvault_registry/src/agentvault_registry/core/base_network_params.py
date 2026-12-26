"""
core/base_network_params.py — Canonical Locked Parameter Set

Every federated registry must comply with these values exactly.
Deviation on CRITICAL/HIGH params triggers immediate or 48-hour quarantine.

Imported by:
  - services/federation_policy_validator.py  (validation)
  - services/federation_compliance_monitor.py (drift detection)
  - background_tasks/compliance_poller.py     (hash check)

Author: OWL-23 / Phase 1 Implementation
Date: 2026-03-12
"""
import math
import os
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Any, List, Optional, Tuple


class DriftSeverity(str, Enum):
    CRITICAL = "CRITICAL"   # Immediate quarantine, no grace
    HIGH     = "HIGH"       # 48-hour grace → quarantine
    MEDIUM   = "MEDIUM"     # 7-day grace → quarantine
    LOW      = "LOW"        # 14-day grace → soft quarantine


# ── LOCKED PARAMETERS ─────────────────────────────────────────────────────────
# These must match EXACTLY in submitted policy. Any deviation = admission denied.
# Keys use dotted path notation; deep_get() in the validator traverses nested dicts.

LOCKED_PARAMS: Dict[str, Any] = {
    # Supply integrity
    "supply_integrity.supply_invariant_check_enabled": True,
    "supply_integrity.auto_lockdown_on_invariant_breach": True,
    "supply_integrity.opa_minting_ban_for_federated_teg": True,
    "supply_integrity.eventstore_double_entry_validation": True,
    "supply_integrity.genesis_only_minting": True,
    "supply_integrity.cryptographic_mint_signatures_required": True,
    # Fee engine
    # Fee rates are governance-configurable. Current network values (2026-04-19):
    # 0.5% base, 5% max velocity-scaled. If governance moves these values, update
    # this file in the same PR as the policy-change proposal so the compliance
    # validator stays aligned with the live network.
    "transaction_fees.base_rate_percent": 0.5,
    "transaction_fees.max_rate_percent": 5.0,
    "transaction_fees.velocity_scaling_factor": 1.0,
    "transaction_fees.destination": "treasury_recycle",
    # Staking rewards
    "staking_rewards.max_apy_percent": 15.0,
    "staking_rewards.decay_steepness_k": 0.05,
    "staking_rewards.circuit_breaker_tvl_percent": 75.0,
    "staking_rewards.reputation_floor_for_rewards": 0.05,
    "staking_rewards.slashing_insurance_prohibited": True,
    # Enforcement
    "enforcement.force_unstake_enabled": True,
    "enforcement.force_unstake_min_penalty_percent": 10,
    "enforcement.fourth_offense_auto_suspend": True,
    "enforcement.slashing_insurance": "PROHIBITED",
    # EigenTrust canonical algorithm constants
    "reputation.eigentrust.teleportation_alpha": 0.15,
    "reputation.eigentrust.epoch_decay": 0.95,
    "reputation.eigentrust.volume_weight_exponent": 0.3,
    # Governance hard caps
    "governance.max_lock_days": 365,
    "governance.flexible_stake_ve_multiplier_max": 0.01,
}


# ── BOUNDED PARAMETERS ────────────────────────────────────────────────────────
# These must fall within [min, max]. None = no bound on that side.

BOUNDED_PARAMS: Dict[str, Dict[str, Optional[float]]] = {
    "transaction_fees.velocity_target":               {"min": 0.5,   "max": 2.0},
    "staking_rewards.min_apy_percent":                {"min": 0.5,   "max": 5.0},
    "staking_rewards.tvl_target_percent":             {"min": 20.0,  "max": 60.0},
    "staking_rewards.treasury_buffer_warning_days":   {"min": 7,     "max": 90},
    "enforcement.reputation_bond_min_avt":            {"min": 50,    "max": None},
    "enforcement.bond_maturity_min_transactions":     {"min": 5,     "max": None},
    "enforcement.bond_maturity_min_age_days":         {"min": 7,     "max": None},
    # §BONDFILL-3 (2026-09-11) — the trust gate becomes RELATIVE, and maturity unlocks capital.
    # `bond_min_eigentrust_at_maturity` (floor 0.10) is RETIRED: an absolute threshold on a
    # NORMALISED vector cannot be met — on EU the whole vector sums to 1.0, the treasury holds
    # 99.67% of it, and the best real agent held 0.00028. Worse, every new agent SHRINKS every
    # existing share, so that gate got harder the more successful the network became. It was
    # also guarding a key NO CODE READ (the gate read `reputation_bond.min_eigentrust`, unbounded).
    "enforcement.bond_maturity_min_trust_percentile": {"min": 50,    "max": 95},
    # Evidence floor: distinct counterparties, owned by OTHER developers, who rated the agent
    # satisfactory. Ten settlements with one friend is not ten opinions.
    "enforcement.bond_maturity_min_rated_peers":      {"min": 3,     "max": 100},
    # 🔴 THE INVARIANT: max 80, so MATURED NEVER MEANS UNBONDED. There is always residual skin
    # in the game, and maturity can never be declared into a free pass. The resolver enforces
    # the ceiling at USE time as well, because an env knob does not pass through this table.
    "enforcement.bond_maturity_releases_percent":     {"min": 0,     "max": 80},
    "enforcement.offense_window_days":                {"min": 30,    "max": 365},
    "enforcement.frozen_balance_release_days":        {"min": 90,    "max": None},
    "reputation.eigentrust.convergence_epsilon_max":  {"min": None,  "max": 1e-4},
    "reputation.eigentrust.max_iterations_min":       {"min": 50,    "max": None},
    "reputation.eigentrust.cosine_similarity_threshold_min": {"min": 0.20, "max": None},
    "reputation.epoch_duration_hours":                {"min": 1,     "max": 24},
    "governance.standard_quorum_percent":             {"min": 5,     "max": 40},
    "governance.standard_pass_percent":               {"min": 40,    "max": 70},
    "governance.policy_change_quorum_percent":        {"min": 20,    "max": 50},
    "governance.policy_change_pass_percent":          {"min": 55,    "max": 80},
    "governance.min_stake_to_propose_avt":            {"min": 10,    "max": 10000},
    # §TRUSTPOLICY (2026-09-11) — a frame decides what it does about a peer it
    # distrusts, within bounds the network can state. The floor on
    # min_interactions is the important one: acting on a peer with almost no
    # evidence is how the Beta(1,1) prior (0.5 = "nothing observed") gets
    # mistaken for a bad reputation.
    "peer_trust.min_interactions":                   {"min": 5,     "max": 1000},
    "peer_trust.warn_below":                         {"min": 0.10,  "max": 0.95},
    "peer_trust.restrict_below":                     {"min": 0.10,  "max": 0.90},
    "peer_trust.suspend_below":                      {"min": 0.05,  "max": 0.80},
    "peer_trust.recover_margin":                     {"min": 0.01,  "max": 0.30},
}


# ── SEVERITY MAP ──────────────────────────────────────────────────────────────
# Maps each locked param to its drift response severity.

PARAM_SEVERITY: Dict[str, DriftSeverity] = {
    "supply_integrity.supply_invariant_check_enabled":         DriftSeverity.CRITICAL,
    "supply_integrity.auto_lockdown_on_invariant_breach":      DriftSeverity.CRITICAL,
    "supply_integrity.opa_minting_ban_for_federated_teg":      DriftSeverity.CRITICAL,
    "supply_integrity.eventstore_double_entry_validation":     DriftSeverity.CRITICAL,
    "supply_integrity.genesis_only_minting":                   DriftSeverity.CRITICAL,
    "supply_integrity.cryptographic_mint_signatures_required": DriftSeverity.CRITICAL,
    "transaction_fees.base_rate_percent":                      DriftSeverity.HIGH,
    "transaction_fees.max_rate_percent":                       DriftSeverity.HIGH,
    "transaction_fees.velocity_scaling_factor":                DriftSeverity.HIGH,
    "transaction_fees.destination":                            DriftSeverity.HIGH,
    "staking_rewards.max_apy_percent":                         DriftSeverity.HIGH,
    "staking_rewards.decay_steepness_k":                       DriftSeverity.MEDIUM,
    "staking_rewards.circuit_breaker_tvl_percent":             DriftSeverity.MEDIUM,
    "staking_rewards.reputation_floor_for_rewards":            DriftSeverity.MEDIUM,
    "staking_rewards.slashing_insurance_prohibited":           DriftSeverity.HIGH,
    "enforcement.force_unstake_enabled":                       DriftSeverity.HIGH,
    "enforcement.force_unstake_min_penalty_percent":           DriftSeverity.HIGH,
    "enforcement.fourth_offense_auto_suspend":                 DriftSeverity.HIGH,
    "enforcement.slashing_insurance":                          DriftSeverity.HIGH,
    "reputation.eigentrust.teleportation_alpha":               DriftSeverity.HIGH,
    "reputation.eigentrust.epoch_decay":                       DriftSeverity.HIGH,
    "reputation.eigentrust.volume_weight_exponent":            DriftSeverity.MEDIUM,
    "governance.max_lock_days":                                DriftSeverity.LOW,
    "governance.flexible_stake_ve_multiplier_max":             DriftSeverity.LOW,
}

# Grace periods in hours (0 = immediate quarantine)
GRACE_PERIOD_HOURS: Dict[DriftSeverity, int] = {
    DriftSeverity.CRITICAL: 0,
    DriftSeverity.HIGH:     48,
    DriftSeverity.MEDIUM:   168,   # 7 days
    DriftSeverity.LOW:      336,   # 14 days
}


# ── WHAT A FEDERATED FRAME CANNOT CHANGE ON ITS OWN (V0685 85-WI, D6-393 and D6-601) ────────────────
# The tables above are what the admission validator and the compliance monitor hold a frame's document to. A frame
# that is federated is bound by them at the places its own code reads and writes the document too: a local write that
# names another value is refused, and the value the network locks is the one the frame computes and charges, whatever
# a stored row says. These are the five settings the engine and the fee read:

FRAME_LOCKED_PATHS: Tuple[str, ...] = (
    "transaction_fees.velocity_scaling_factor",
    "transaction_fees.destination",
    "reputation.eigentrust.teleportation_alpha",
    "reputation.eigentrust.epoch_decay",
    "reputation.eigentrust.volume_weight_exponent",
)

# The three bounds above that name a LIMIT ("_min", "_max") and not the setting the engine reads: the document key the
# limit holds, and the side it limits. (reputation.epoch_duration_hours is bounded under its own name.)
LIMIT_KEYS: Dict[str, Tuple[str, str]] = {
    "reputation.eigentrust.max_iterations_min":              ("reputation.eigentrust.max_iterations", "min"),
    "reputation.eigentrust.convergence_epsilon_max":         ("reputation.eigentrust.convergence_epsilon", "max"),
    "reputation.eigentrust.cosine_similarity_threshold_min": ("reputation.eigentrust.cosine_similarity_threshold", "min"),
}


def setting_bounds() -> Dict[str, Dict[str, Optional[float]]]:
    """The declared bound of each setting the EigenTrust++ engine reads, under the document key the engine reads."""
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for key, (setting, side) in LIMIT_KEYS.items():
        limit = BOUNDED_PARAMS[key][side]
        out[setting] = {"min": limit if side == "min" else None, "max": limit if side == "max" else None}
    out["reputation.epoch_duration_hours"] = dict(BOUNDED_PARAMS["reputation.epoch_duration_hours"])
    return out


def is_federated_frame(environ=None) -> bool:
    """True when this frame is a member of the federation: its environment does not say FEDERATION_ENABLED=false.

    It is the answer the frame's registry card publishes as capabilities.federation_enabled (an unset variable reads
    true there too), so the card and the code that holds the frame to the network's values cannot disagree. A frame
    that runs on its own (air-gapped, no peers) sets it false and keeps every setting here as a local choice.
    """
    env = os.environ if environ is None else environ
    raw = env.get("FEDERATION_ENABLED", "")
    if not raw:
        return True
    return str(raw).strip().lower() in ("true", "1", "yes", "on")


def _dig(doc: Any, path: str) -> Any:
    cur = doc
    for key in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def same_as_locked(value: Any, locked: Any) -> bool:
    """The admission validator's comparison: a float lock is met within 1e-9, anything else exactly."""
    if isinstance(locked, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            return abs(float(value) - locked) <= 1e-9
        except OverflowError:
            return False
    return value == locked


# ── THE FEE LIMITS OF A REGISTRY (V0685 85-FL) ────────────────────────────────────────────────────────────────────
# ONE function answers "what is this registry's fee held to": the write paths of the fee document, the charge, the
# frame-invitation approve and the registry card all ask it, so they cannot differ.
#
#   network  a federated registry (the genesis included) is held to the network's fee limits: every locked fee setting
#            exactly (LOCKED_PARAMS) and the bounded one inside its range (BOUNDED_PARAMS). So is an operator whose frame
#            says nothing of its own.
#   frame    an operator of a STANDALONE frame is held to that frame's own fee numbers: the four OPERATOR_FRAME_FEE_*
#            variables the cloud provisioner wrote into its environment at provisioning (a number left empty is the
#            network's number for that setting; the bounded range is the network's).
#   none     a standalone registry (FEDERATION_ENABLED=false, not an operator) has no fee limits beyond the sanity
#            checks of the document's own validator.

FEE_PREFIX = "transaction_fees."
KIND_NETWORK, KIND_FRAME, KIND_NONE = "network", "frame", "none"

# The four variables (declared in config/switches.json with an empty default: empty is the network's number), and the
# fee setting each states. A tuple of names, so the switch scan finds every one of them.
OPERATOR_FRAME_FEE_NAMES: Tuple[str, ...] = (
    "OPERATOR_FRAME_FEE_BASE_RATE_PERCENT",
    "OPERATOR_FRAME_FEE_MAX_RATE_PERCENT",
    "OPERATOR_FRAME_FEE_VELOCITY_SCALING_FACTOR",
    "OPERATOR_FRAME_FEE_DESTINATION",
)
OPERATOR_FRAME_FEE_ENV: Dict[str, str] = dict(zip(
    ("transaction_fees.base_rate_percent", "transaction_fees.max_rate_percent",
     "transaction_fees.velocity_scaling_factor", "transaction_fees.destination"),
    OPERATOR_FRAME_FEE_NAMES))


@dataclass(frozen=True)
class FeeLimits:
    """The fee limits of one registry. `locked` is a setting held to one number, `bounded` a setting held to a range."""
    kind: str
    locked: Dict[str, Any]
    bounded: Dict[str, Dict[str, Optional[float]]]
    why: str           # the reason a refusal gives: "this frame is federated", ...

    @property
    def whose(self) -> str:
        """Whose limit it is, as a refusal names it."""
        return {KIND_NETWORK: "the network", KIND_FRAME: "this frame"}.get(self.kind, "")

    @property
    def paths(self) -> Tuple[str, ...]:
        return tuple(self.locked) + tuple(self.bounded)


def _frame_fee_numbers(environ=None) -> Dict[str, Any]:
    """The fee numbers an operator's environment states for its frame. An empty or unreadable one is not stated: that
    setting stays the network's (the stricter reading), never a number invented from garbage."""
    out: Dict[str, Any] = {}
    path_of = {name: path for path, name in OPERATOR_FRAME_FEE_ENV.items()}
    for name in OPERATOR_FRAME_FEE_NAMES:
        path = path_of[name]
        raw = str((environ if environ is not None else os.environ).get(name, "") or "").strip()
        if not raw:
            continue
        if path == "transaction_fees.destination":
            out[path] = raw
            continue
        try:
            x = float(raw)
        except ValueError:
            continue
        if math.isfinite(x) and x >= 0:
            out[path] = x
    return out


def fee_limits(environ=None) -> FeeLimits:
    """What this registry's fee is held to (see the block above). Reads the environment, never the database, never
    raises. An operator is held to the network's limits (to its own numbers where its environment states them); a
    frame is held to them while `is_federated_frame` reads true: FEDERATION_ENABLED unset, or true/1/yes/on. Any other
    value, `false` and a misspelling alike, reads as standalone and holds nothing (KIND_NONE): the card publishes the
    same predicate, so the two agree, and a typo there frees the frame from the limits."""
    env = os.environ if environ is None else environ
    locked = {p: v for p, v in LOCKED_PARAMS.items() if p.startswith(FEE_PREFIX)}
    bounded = {p: dict(b) for p, b in BOUNDED_PARAMS.items() if p.startswith(FEE_PREFIX)}
    if str(env.get("OPERATOR_DID", "") or "").strip():
        own = _frame_fee_numbers(environ)
        if own:
            return FeeLimits(KIND_FRAME, {**locked, **own}, bounded,
                             "this registry is an operator of a standalone frame, which states these numbers")
        return FeeLimits(KIND_NETWORK, locked, bounded,
                         "this registry is an operator whose frame states no fee numbers of its own")
    if is_federated_frame(env):
        return FeeLimits(KIND_NETWORK, locked, bounded, "this frame is federated")
    return FeeLimits(KIND_NONE, {}, {}, "this registry is standalone (FEDERATION_ENABLED=false)")


def frame_lock_problems(doc: Dict[str, Any]) -> List[str]:
    """What a federated frame's document says that the network locks otherwise (an unset or null setting is not one).

    The ENGINE constants only: the fee settings of FRAME_LOCKED_PATHS are held by fee_limits() (V0685 85-FL), whose
    refusals federation_policy_validator.fee_limit_problems words."""
    problems: List[str] = []
    for path in FRAME_LOCKED_PATHS:
        if path.startswith(FEE_PREFIX):
            continue
        value = _dig(doc, path)
        if value is None:
            continue
        locked = LOCKED_PARAMS[path]
        if not same_as_locked(value, locked):
            problems.append(f"'{path}' = {value!r} is locked by the network at {locked!r}: this frame is federated, "
                            f"so the value cannot be changed here")
    return problems


def setting_limit_problems(doc: Dict[str, Any]) -> List[str]:
    """The engine settings a document holds outside the limits the network declares for them (every frame)."""
    problems: List[str] = []
    for key, (setting, side) in LIMIT_KEYS.items():
        value = _dig(doc, setting)
        if value is None:
            continue
        limit = BOUNDED_PARAMS[key][side]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append(f"'{setting}' = {value!r} must be a number")
            continue
        try:
            x = float(value)
        except OverflowError:
            x = float("nan")
        if not math.isfinite(x):
            problems.append(f"'{setting}' = {value!r} is not a number the engine can use")
            continue
        if (side == "min" and x < limit) or (side == "max" and x > limit):
            word = "at least" if side == "min" else "at most"
            problems.append(f"'{setting}' = {value!r} is outside what the network allows: {word} {limit!r} "
                            f"(the declared bound '{key}')")
    return problems
