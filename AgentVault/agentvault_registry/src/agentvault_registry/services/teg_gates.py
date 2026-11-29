"""V0677 77-K5 (design 7, sessionlogs2026/DESIGN_2026-11-25_REGISTRY_CARD.md): the gates this registry's TEG states.

Two gates that decide money movement live on the TEG, not here: the ledger gate (no new value movement while the ledger
cannot record it) and the partner rule (a cross-TEG leg only with a current partner). The TEG states how each is set
(GET /api/v1/gates, its core/gates.py); this module asks, keeps the answer, and hands it to the one posture reader
(services/registry_card_posture), so the public configuration and the 0.7 card's signed posture block say it.

- Read at most once a minute per worker (the public configuration is read on every console load; the answer moves only
  when the TEG is recreated with other settings).
- A failed read keeps the last answer this worker had, so a TEG restart does not flip the card's tag back and forth;
  before the first answer every value is null (unknown), never a guess.
- Only the three known keys, each checked against the words the TEG can say: nothing the TEG sends reaches the signed
  card unless it is one of them.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

GATE_KEYS = ("ledger_gate_mode", "ledger_gate_inert", "partner_rule_mode")
_LEDGER_MODES = ("off", "shadow", "enforce")
_PARTNER_MODES = ("enforce", "shadow", "off")
_TTL_SECONDS = 60.0
_TIMEOUT_SECONDS = 3.0

# this worker's last answer, and when it last asked
_STATE: Dict[str, Any] = {"value": None, "asked_at": None}


def unknown() -> Dict[str, Any]:
    return {k: None for k in GATE_KEYS}


def _checked(raw: Dict[str, Any]) -> Dict[str, Any]:
    """The three keys from the TEG's answer; a value outside the words the TEG can say is null."""
    ledger = raw.get("ledger_gate_mode")
    inert = raw.get("ledger_gate_inert")
    partner = raw.get("partner_rule_mode")
    return {
        "ledger_gate_mode": ledger if ledger in _LEDGER_MODES else None,
        "ledger_gate_inert": inert if isinstance(inert, bool) else None,
        "partner_rule_mode": partner if partner in _PARTNER_MODES else None,
    }


async def teg_gates(now: Optional[float] = None) -> Dict[str, Any]:
    """The TEG's statement of its gates: the cached answer when it is younger than a minute, else a fresh read."""
    now = time.monotonic() if now is None else now
    asked_at = _STATE["asked_at"]
    if asked_at is not None and now - asked_at < _TTL_SECONDS:
        return dict(_STATE["value"] or unknown())
    _STATE["asked_at"] = now
    try:
        from ..teg_client import get_teg_client
        raw = await asyncio.wait_for(get_teg_client().get_gates(), timeout=_TIMEOUT_SECONDS)
        _STATE["value"] = _checked(raw)
    except Exception as e:  # noqa: BLE001 (the last answer stands; the public configuration must answer)
        logger.info("[TEG-GATES] the TEG did not state its gates (%s); %s", type(e).__name__,
                    "keeping the last answer" if _STATE["value"] else "stated as unknown")
    return dict(_STATE["value"] or unknown())


def _reset_for_tests() -> None:
    _STATE.update({"value": None, "asked_at": None})


__all__ = ["GATE_KEYS", "teg_gates", "unknown"]
