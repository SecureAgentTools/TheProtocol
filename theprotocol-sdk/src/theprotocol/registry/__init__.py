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
from .cost_composition import (
    SIGNED_CANONICAL_PATHS,
    compute_total_cost,
    extract_signed_payload,
)
from .card_verify import extract_paths, verify_registry_card
from .distribution_report import VerifyResult, verify_distribution_envelope
from .audit_evidence import EvidenceResult, make_bundle as make_audit_evidence_bundle, verify_bundle as verify_audit_evidence
from . import audit_openings
from .regulatory_certificate import CertificateReport, verify_certificate as verify_regulatory_certificate
from .acceptance import AcceptanceReport, verify_acceptance
from .approval_plan import PlanResult, verify_plan as verify_approval_plan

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
