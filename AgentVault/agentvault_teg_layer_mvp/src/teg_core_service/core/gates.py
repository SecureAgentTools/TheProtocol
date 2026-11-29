"""V0677 77-K5 (design 7, sessionlogs2026/DESIGN_2026-11-25_REGISTRY_CARD.md): the gates this TEG runs, stated to its registry.

The registry's card states how the registry is set up (its posture block) and its public configuration publishes the same
values. Two of those settings live on the TEG, not the registry, so the registry could only have guessed them: the ledger
gate (core/ledger_gate.py, TEG_LEDGER_GATE_MODE: no new value movement while the ledger cannot record it) and the partner
rule (core/cross_teg/partner_rule.py, CROSS_TEG_PARTNER_RULE_MODE: a cross-TEG leg only with a current partner). The TEG
states them here, from the same readers the gates themselves use, and GET /api/v1/gates serves the statement.

Only how each gate is SET: no reading of the ledger, no partner list, no host, port or path (what only the edge knows
stays off the card). The values move only when the TEG is recreated with other settings.
"""
from __future__ import annotations

from typing import Any, Dict

GATE_KEYS = ("ledger_gate_mode", "ledger_gate_inert", "partner_rule_mode")


def gates_statement() -> Dict[str, Any]:
    """The statement: each key read by the function its gate decides with."""
    from .cross_teg.partner_rule import mode as partner_rule_mode
    from .ledger_gate import configured as ledger_gate_configured

    ledger = ledger_gate_configured()
    out = {
        "ledger_gate_mode": ledger["mode"],         # off | shadow | enforce
        "ledger_gate_inert": ledger["inert"],       # true: the balance outbox is off, the gate has nothing to act on
        "partner_rule_mode": partner_rule_mode(),   # enforce | shadow | off
    }
    assert tuple(out) == GATE_KEYS
    return out


__all__ = ["GATE_KEYS", "gates_statement"]
