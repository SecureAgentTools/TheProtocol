"""V0677 77-K1 (design 7, part K4): the registry card's posture block and /public/registry-config read one function.

The card states how the running registry is set up, typed by nobody, from the same readers the public configuration uses:
posture_fields() is the one reader, and the public configuration takes these keys from it (main.py), so the two can never
say different things. It states only what the public configuration already publishes, which is public by design: a mode,
a switch, a role. Never an internal host, port or path.

Not stated here, because the public configuration does not publish them today (adding one means adding it there first):
the policy engine's mode, the bond's mode, who governs code, the legal texts' versions, the languages, the MCP endpoints
and tool counts, the published circuits, the kit's version.
"""
from __future__ import annotations

import os
from typing import Any, Dict

# The posture keys, in the order the card lists them; each is a key of /api/v1/public/registry-config with the same value.
POSTURE_KEYS = (
    "environment",                 # sandbox | production (core/registry_environment); also the card's identity.environment
    "is_federated_operator",       # this registry's role: a cloud operator under a frame (true) or a frame (false)
    "governance_weight_mode",      # what weighs a vote (services/membership)
    "governance_presence_mode",    # whether a member's vote is confirmed on a device
    "commons_enabled",             # seasons, submissions and ballots (services/commons)
    "federation_ballot_mode",      # federation proposals decided by one ballot per registry (services/federation_ballot)
    "liability_mode",              # liability mandates: off | shadow | enforce (routers/liability)
    "code_distributions_enabled",  # an organization's release lines (services/code_distributions)
    "regulator_role_enabled",      # this frame holds the regulator role (services/regulator_role.holds_role)
    "audit_grants_enabled",        # audit grants are served (services/audit_grants)
    "compliance_packs_mode",       # an organization's compliance packs: off | shadow | enforce
    # V0677 77-K5: the two gates that live on the TEG, as the TEG states them (services/teg_gates; null before its answer)
    "ledger_gate_mode",            # no new value movement while the ledger cannot record it: off | shadow | enforce
    "ledger_gate_inert",           # true: the TEG's balance outbox is off, so the ledger gate has nothing to act on
    "partner_rule_mode",           # a cross-TEG leg only with a current partner: enforce | shadow | off
)


async def posture_fields() -> Dict[str, Any]:
    """The posture keys and their values, each read by the function /public/registry-config read it with."""
    from agentvault_registry.core.registry_environment import registry_environment
    from agentvault_registry.routers.liability import liability_mode
    from agentvault_registry.routers.org_compliance_pack import frame_mode as pack_frame_mode
    from agentvault_registry.services import regulator_role
    from agentvault_registry.services.audit_grants import enabled as audit_grants_enabled
    from agentvault_registry.services.code_distributions import enabled as code_distributions_enabled
    from agentvault_registry.services.commons import commons_enabled
    from agentvault_registry.services.federation_ballot import ballot_mode
    from agentvault_registry.services.membership import presence_mode, weight_mode
    from agentvault_registry.services.teg_gates import teg_gates

    fields: Dict[str, Any] = {
        "environment": registry_environment(),
        "is_federated_operator": os.environ.get("MINTING_AUTHORITY") == "disabled",
        "governance_weight_mode": weight_mode(),
        "governance_presence_mode": presence_mode(),
        "commons_enabled": commons_enabled(),
        "federation_ballot_mode": ballot_mode(),
        "liability_mode": liability_mode(),
        "code_distributions_enabled": code_distributions_enabled(),
        "regulator_role_enabled": bool(await regulator_role.holds_role()),
        "audit_grants_enabled": audit_grants_enabled(),
        "compliance_packs_mode": pack_frame_mode(),
        **(await teg_gates()),
    }
    assert tuple(fields) == POSTURE_KEYS
    return fields


# V0680 80-RC: the two regulation gates' modes, published by /public/registry-config (NOT on the card: the card's shapes are frozen, and
# stating them there waits for a later card step, session-lead's ruling 2026-11-30 02:04Z). The console's jurisdiction section reads them
# for this registry's own card, to say what each regulated act's rail does; for a peer's card it says the mode is not stated.
REGULATION_POSTURE_KEYS = (
    "jurisdiction_mode",             # the jurisdiction gate (services/jurisdiction): off | shadow | enforce, as the gate acts on it
    "regulatory_certificates_mode",  # whether a held certificate is cover (services/regulatory_certificates): off | shadow | enforce
)


def regulation_fields() -> Dict[str, Any]:
    """The regulation gates' modes as they act: the jurisdiction gate observes on any value but off and enforce (check_jurisdiction,
    and REGAUTH runs on any value but off), so such a value is stated as shadow; the certificates' mode reader already normalizes."""
    from agentvault_registry.services import jurisdiction, regulatory_certificates
    jm = jurisdiction.mode()
    fields: Dict[str, Any] = {
        "jurisdiction_mode": jm if jm in ("off", "enforce") else "shadow",
        "regulatory_certificates_mode": regulatory_certificates.mode(),
    }
    assert tuple(fields) == REGULATION_POSTURE_KEYS
    return fields


__all__ = ["POSTURE_KEYS", "posture_fields", "REGULATION_POSTURE_KEYS", "regulation_fields"]
