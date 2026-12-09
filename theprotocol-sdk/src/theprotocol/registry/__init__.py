"""TheProtocol Registry Card v0.3 — SDK helpers.

Reference implementations:
  - compute_total_cost(agent_card, host_registry_card) → buyer cost breakdown
  - verify_registry_card(card, jwks) → True if signature verifies (EdDSA)
  - extract_signed_payload(card) → 13 canonical paths in deterministic order
  - verify_distribution_envelope(envelope, jwks) → an organization's signed release report or change record, offline (V0667 D7)
  - verify_audit_evidence(bundle, pubkey_b64) → an audit grant's evidence bundle, offline (V0671 71-A6)
  - audit_openings: seal, open and check a ZKP opening under an audit grant, offline (V0671 71-A7)
  - verify_acceptance(agreement, delivery, verdict, checker_keys=...) → an agreed test's verdict on a delivery, offline (V0677 77-A7)
  - verify_approval_plan(facts, decision, pubkey_b64, amendments=..., resumes=...) → an approval plan's statements, offline (V0678 77-P3)

Spec: https://docs.theprotocol.cloud/specs/registry-card-v0.3
"""
from importlib import import_module
from typing import TYPE_CHECKING, Any

from .cost_composition import (
    SIGNED_CANONICAL_PATHS,
    compute_total_cost,
    extract_signed_payload,
)
from .card_verify import extract_paths, verify_registry_card
from . import audit_openings
from .approval_plan import PlanResult, verify_plan as verify_approval_plan

# The four modules a person runs as a command (`python -m theprotocol.registry.<module>`) are imported on first use of a
# name they export, not here: runpy prints a RuntimeWarning when the module it runs is already in sys.modules once its
# package is imported (V0680 80-SW). name -> (module, the name in that module)
_LAZY = {
    "VerifyResult": ("distribution_report", "VerifyResult"),
    "verify_distribution_envelope": ("distribution_report", "verify_distribution_envelope"),
    "EvidenceResult": ("audit_evidence", "EvidenceResult"),
    "make_audit_evidence_bundle": ("audit_evidence", "make_bundle"),
    "verify_audit_evidence": ("audit_evidence", "verify_bundle"),
    "CertificateReport": ("regulatory_certificate", "CertificateReport"),
    "verify_regulatory_certificate": ("regulatory_certificate", "verify_certificate"),
    "AcceptanceReport": ("acceptance", "AcceptanceReport"),
    "verify_acceptance": ("acceptance", "verify_acceptance"),
}

if TYPE_CHECKING:  # what a type checker and an editor read; at run time the names come from __getattr__ below
    from .acceptance import AcceptanceReport, verify_acceptance
    from .audit_evidence import EvidenceResult, make_bundle as make_audit_evidence_bundle, verify_bundle as verify_audit_evidence
    from .distribution_report import VerifyResult, verify_distribution_envelope
    from .regulatory_certificate import CertificateReport, verify_certificate as verify_regulatory_certificate


def __getattr__(name: str) -> Any:
    try:
        module, attr = _LAZY[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    value = getattr(import_module(f".{module}", __name__), attr)
    globals()[name] = value  # once read, a plain attribute
    return value


def __dir__() -> list:
    return sorted(set(globals()) | set(_LAZY))

__all__ = [
    "PlanResult",
    "verify_approval_plan",
    "SIGNED_CANONICAL_PATHS",
    "compute_total_cost",
    "extract_signed_payload",
    "extract_paths",
    "verify_registry_card",
    "verify_distribution_envelope",
    "VerifyResult",
    "verify_audit_evidence",
    "make_audit_evidence_bundle",
    "EvidenceResult",
    "audit_openings",
    "verify_regulatory_certificate",
    "CertificateReport",
    "verify_acceptance",
    "AcceptanceReport",
]
