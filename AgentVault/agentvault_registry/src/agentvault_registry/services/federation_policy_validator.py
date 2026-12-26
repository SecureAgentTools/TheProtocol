"""
services/federation_policy_validator.py — Federation Policy Admission Validator

Validates a submitted policy JSON against the canonical locked parameter set
(core/base_network_params.py) and returns a structured ValidationResult.

Called by:
  - routers/federation_admission.py  (POST /request-admission, POST /validate-policy)
  - services/federation_compliance_monitor.py (re-validate on drift)

Author: OWL-23 / Phase 1 Implementation
Date: 2026-03-12
"""
import hashlib
import json
import math
import logging
from dataclasses import dataclass, field
from typing import Any, List, Literal, Optional

from ..core.base_network_params import (
    BOUNDED_PARAMS,
    GRACE_PERIOD_HOURS,
    LOCKED_PARAMS,
    PARAM_SEVERITY,
    DriftSeverity,
    FeeLimits,
    fee_limits,
)

logger = logging.getLogger(__name__)


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class PolicyViolation:
    path: str
    required: Any                                         # For locked params
    submitted: Any
    bounds: Optional[dict]                                # For bounded params, else None
    violation_type: Literal["locked_mismatch", "out_of_bounds", "enforcement_too_weak"]
    severity: DriftSeverity

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "required": self.required,
            "submitted": self.submitted,
            "bounds": self.bounds,
            "violation_type": self.violation_type,
            "severity": self.severity.value,
        }


@dataclass
class ValidationResult:
    valid: bool
    violations: List[PolicyViolation] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    submitted_hash: str = ""   # SHA-256 of canonical JSON, stored on admission

    def to_dict(self) -> dict:
        return {
            "valid": self.valid,
            "violations": [v.to_dict() for v in self.violations],
            "warnings": self.warnings,
            "submitted_hash": self.submitted_hash,
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def deep_get(d: dict, path: str, default: Any = None) -> Any:
    """
    Traverse a nested dict using a dotted-path key.
    Returns `default` if any key in the path is missing.

    Examples:
        deep_get({"a": {"b": 1}}, "a.b")  → 1
        deep_get({"a": {}}, "a.b.c")      → None
    """
    keys = path.split(".")
    current = d
    for key in keys:
        if not isinstance(current, dict):
            return default
        current = current.get(key, None)
        if current is None:
            return default
    return current


def _canonical_hash(policy_json: dict) -> str:
    """Return SHA-256 hex digest of the canonically serialized policy JSON."""
    canonical = json.dumps(policy_json, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ── The two checks, as functions (V0685 85-FL): the admission validator below runs them over every locked and bounded
# parameter; the fee limits of a registry (core/base_network_params.fee_limits) run the same code over the fee settings,
# for the policy writes and for the frame-invitation approve. ───────────────

def _finite_number(value: Any) -> Optional[float]:
    """V0688 87-FU: `value` as a number the limits can compare, or None for what they cannot: a truth value (True is not the locked 1.0), NaN and
    infinity (every comparison with NaN is false, so it passed a range), and an integer too large for a float (OverflowError was a 500 on every write
    and a crash in the approve). A numeric string is read as a number, as the bounded check always did. None is a violation wherever a number is asked."""
    if isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def locked_violations(policy_json: dict, locked: dict, *, missing_is_violation: bool = True) -> List[PolicyViolation]:
    """The locked parameters `policy_json` does not hold exactly. A missing one is a violation at admission; a write
    check passes missing_is_violation=False (an unset or null setting is not a refusal there)."""
    violations: List[PolicyViolation] = []
    for path, required_value in locked.items():
        submitted_value = deep_get(policy_json, path, default=None)

        if submitted_value is None:
            if not missing_is_violation:
                continue
            # Treat missing locked param as a mismatch
            violations.append(PolicyViolation(
                path=path,
                required=required_value,
                submitted=None,
                bounds=None,
                violation_type="locked_mismatch",
                severity=PARAM_SEVERITY.get(path, DriftSeverity.HIGH),
            ))
            continue

        # Numeric tolerance for float comparisons. V0688 87-FU: only a number is compared to a locked number (a string, a truth value, NaN or a value
        # too large for a float is a mismatch, as the card it came from said something else), and a truth value never equals a locked number
        if isinstance(required_value, float):
            num = _finite_number(submitted_value) if isinstance(submitted_value, (int, float)) else None
            mismatch = num is None or abs(num - required_value) > 1e-9
        else:
            mismatch = submitted_value != required_value or isinstance(submitted_value, bool) != isinstance(required_value, bool)
        if mismatch:
            violations.append(PolicyViolation(
                path=path,
                required=required_value,
                submitted=submitted_value,
                bounds=None,
                violation_type="locked_mismatch",
                severity=PARAM_SEVERITY.get(path, DriftSeverity.HIGH),
            ))
    return violations


def bounded_violations(policy_json: dict, bounded: dict, warnings: Optional[List[str]] = None) -> List[PolicyViolation]:
    """The bounded parameters `policy_json` holds outside [min, max]; a missing one is a warning, never a violation."""
    violations: List[PolicyViolation] = []
    warnings = [] if warnings is None else warnings
    for path, bounds in bounded.items():
        submitted_value = deep_get(policy_json, path, default=None)
        if submitted_value is None:
            # Missing bounded params get a warning, not a violation
            # (they'll fall back to defaults at runtime)
            warnings.append(f"Bounded param '{path}' not present in submitted policy — runtime default applies.")
            continue

        val = _finite_number(submitted_value)
        if val is None:
            violations.append(PolicyViolation(
                path=path,
                required=bounds,
                submitted=submitted_value,
                bounds=bounds,
                violation_type="out_of_bounds",
                severity=DriftSeverity.MEDIUM,
            ))
            continue

        min_val = bounds.get("min")
        max_val = bounds.get("max")
        failed = False

        if min_val is not None and val < min_val:
            failed = True
        if max_val is not None and val > max_val:
            failed = True

        if failed:
            violations.append(PolicyViolation(
                path=path,
                required=None,
                submitted=submitted_value,
                bounds=bounds,
                violation_type="out_of_bounds",
                severity=DriftSeverity.MEDIUM,
            ))
        else:
            # Near-boundary warnings (within 10% of limit)
            if min_val is not None and (val - min_val) < (abs(val) * 0.10):
                warnings.append(f"'{path}' = {val} is within 10% of minimum bound {min_val}.")
            if max_val is not None and (max_val - val) < (abs(val) * 0.10):
                warnings.append(f"'{path}' = {val} is within 10% of maximum bound {max_val}.")
    return violations


def fee_limit_violations(doc: dict, limits: Optional[FeeLimits] = None) -> List[PolicyViolation]:
    """The fee settings `doc` holds outside this registry's fee limits (`limits`, default fee_limits()): a locked one
    that is not the locked number, the bounded one outside its range. An unset setting is not one. No limits (a
    standalone registry), no violations."""
    lim = fee_limits() if limits is None else limits
    return (locked_violations(doc, lim.locked, missing_is_violation=False)
            + bounded_violations(doc, lim.bounded))


def _shown(value: Any) -> str:
    """What was submitted, as a refusal quotes it: cut at 60 characters, so a number of thousands of digits is not echoed back whole."""
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def describe_fee_violation(v: PolicyViolation, limits: FeeLimits) -> str:
    """A refusal that names the setting, what is allowed and whose limit it is."""
    if v.violation_type == "locked_mismatch":
        return (f"'{v.path}' = {_shown(v.submitted)} is locked by {limits.whose} at {v.required!r}: {limits.why}, "
                f"so the value cannot be changed here")
    b = v.bounds or {}
    lo, hi = b.get("min"), b.get("max")
    if lo is not None and hi is not None:
        allowed = f"between {lo!r} and {hi!r}"
    elif lo is not None:
        allowed = f"at least {lo!r}"
    else:
        allowed = f"at most {hi!r}"
    return (f"'{v.path}' = {_shown(v.submitted)} is outside what {limits.whose} allows: {allowed} ({limits.why})")


def fee_limit_problems(doc: dict, limits: Optional[FeeLimits] = None) -> List[str]:
    """fee_limit_violations as the refusals a policy write returns (a 4xx names each one)."""
    lim = fee_limits() if limits is None else limits
    return [describe_fee_violation(v, lim) for v in fee_limit_violations(doc, lim)]



# ── Validator ─────────────────────────────────────────────────────────────────

class FederationPolicyValidator:
    """
    Validates a submitted policy JSON against the Base Network Parameters.

    Algorithm (in validate()):
      1. Check every LOCKED_PARAMS path — mismatch → PolicyViolation(locked_mismatch)
      2. Check every BOUNDED_PARAMS path — out of range → PolicyViolation(out_of_bounds)
      3. Check enforcement escalation levels are not weaker than the minimum
      4. Compute canonical SHA-256 hash of the submitted policy
      5. Return ValidationResult
    """

    def validate(self, policy_json: dict) -> ValidationResult:
        violations: List[PolicyViolation] = []
        warnings: List[str] = []

        # ── Step 1: Locked parameter check ────────────────────────────────
        violations.extend(locked_violations(policy_json, LOCKED_PARAMS))

        # ── Step 2: Bounded parameter check ───────────────────────────────
        violations.extend(bounded_violations(policy_json, BOUNDED_PARAMS, warnings))

        # ── Step 3: Enforcement escalation sanity check ────────────────────
        # Verify that level-1 slash is ≥ 5% and level-4 includes 'suspend'
        dispute_cfg = policy_json.get("dispute_escalation", {})
        levels = dispute_cfg.get("levels", {})

        level_1 = levels.get("1", {})
        l1_slash = level_1.get("slash_percent", 0)
        if l1_slash < 5:
            violations.append(PolicyViolation(
                path="dispute_escalation.levels.1.slash_percent",
                required=">=5",
                submitted=l1_slash,
                bounds=None,
                violation_type="enforcement_too_weak",
                severity=DriftSeverity.HIGH,
            ))

        level_4 = levels.get("4", {})
        l4_actions = level_4.get("action_types", [])
        if "suspend" not in l4_actions and "revoke" not in l4_actions:
            violations.append(PolicyViolation(
                path="dispute_escalation.levels.4.action_types",
                required="must include 'suspend' or 'revoke'",
                submitted=l4_actions,
                bounds=None,
                violation_type="enforcement_too_weak",
                severity=DriftSeverity.HIGH,
            ))

        # ── Step 4: Hash ───────────────────────────────────────────────────
        submitted_hash = _canonical_hash(policy_json)

        # ── Step 5: Return ─────────────────────────────────────────────────
        valid = len(violations) == 0
        result = ValidationResult(
            valid=valid,
            violations=violations,
            warnings=warnings,
            submitted_hash=submitted_hash,
        )

        if valid:
            logger.info(f"[FederationPolicyValidator] Policy VALID. Hash: {submitted_hash[:16]}...")
        else:
            logger.warning(
                f"[FederationPolicyValidator] Policy INVALID — {len(violations)} violation(s). "
                f"Highest severity: {max((v.severity for v in violations), key=lambda s: list(DriftSeverity).index(s))}"
            )

        return result
