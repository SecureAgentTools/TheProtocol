"""V0677 77-K5 (design 7, sessionlogs2026/DESIGN_2026-11-25_REGISTRY_CARD.md): the gates this TEG runs, stated to its registry.

The registry's card states how the registry is set up (its posture block) and its public configuration publishes the same
values. Two of those settings live on the TEG, not the registry, so the registry could only have guessed them: the ledger
gate (core/ledger_gate.py, TEG_LEDGER_GATE_MODE: no new value movement while the ledger cannot record it) and the partner
rule (core/cross_teg/partner_rule.py, CROSS_TEG_PARTNER_RULE_MODE: a cross-TEG leg only with a current partner). The TEG
states them here, from the same readers the gates themselves use, and GET /api/v1/gates serves the statement.

V0683 83-ST adds the five settings the registry's switch view could not read, each from the function the TEG decides with:
  federation_licence_mode   core/licence_gate.effective_mode: what the TEG acts in (off | observe | enforce; TEG_FEDERATION_LICENCE_MODE
                            follow resolves to the registry's mode, off until that is read)
  funds_hold_mode           core/funds_hold.mode (off | shadow | enforce; TEG_FUNDS_HOLD_MODE)
  mtls_required             core/internal_auth.teg_mtls_required (TEG_MTLS_REQUIRED)
  onboarding_mint_mounted   api/v1/api.ONBOARDING_MINT_MOUNTED: whether the onboarding mint route is mounted (TEG_ONBOARDING_MINT_ENABLED,
                            decided once when the app is built)
  test_faucet_enabled       api/v1/endpoints_token._testing_faucet_enabled (TEG_TESTING_FAUCET_ENABLED)
The registry's switch view (services/switch_tree) reads these five; the card's posture block and the public configuration still
state only the first three keys (the card is frozen).

Only how each is SET: a mode word or on/off. No reading of the ledger, no partner list, no host, port, path or value of any
setting: a mode is a word from a closed list and the rest are booleans. The route and its audience are unchanged. The values
move only when the TEG is recreated with other settings.
"""
from __future__ import annotations

from typing import Any, Dict

GATE_KEYS = ("ledger_gate_mode", "ledger_gate_inert", "partner_rule_mode")
SETTING_KEYS = ("federation_licence_mode", "funds_hold_mode", "mtls_required", "onboarding_mint_mounted", "test_faucet_enabled")
STATEMENT_KEYS = GATE_KEYS + SETTING_KEYS


def gates_statement() -> Dict[str, Any]:
    """The statement: each key read by the function its gate or setting decides with."""
    from ..api.v1.api import ONBOARDING_MINT_MOUNTED
    from ..api.v1.endpoints_token import _testing_faucet_enabled
    from .cross_teg.partner_rule import mode as partner_rule_mode
    from .funds_hold import mode as funds_hold_mode
    from .internal_auth import teg_mtls_required
    from .ledger_gate import configured as ledger_gate_configured
    from .licence_gate import effective_mode as licence_effective_mode

    ledger = ledger_gate_configured()
    out = {
        "ledger_gate_mode": ledger["mode"],         # off | shadow | enforce
        "ledger_gate_inert": ledger["inert"],       # true: the balance outbox is off, the gate has nothing to act on
        "partner_rule_mode": partner_rule_mode(),   # enforce | shadow | off
        "federation_licence_mode": licence_effective_mode(),   # off | observe | enforce
        "funds_hold_mode": funds_hold_mode(),                  # off | shadow | enforce
        "mtls_required": bool(teg_mtls_required()),
        "onboarding_mint_mounted": bool(ONBOARDING_MINT_MOUNTED),
        "test_faucet_enabled": bool(_testing_faucet_enabled()),
    }
    assert tuple(out) == STATEMENT_KEYS
    return out


__all__ = ["GATE_KEYS", "SETTING_KEYS", "STATEMENT_KEYS", "gates_statement"]
