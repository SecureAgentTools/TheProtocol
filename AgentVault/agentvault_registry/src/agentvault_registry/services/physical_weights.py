"""V0683 83-PH: a settlement whose evidence names another model than the permit certified.

PHYSICAL_WEIGHTS_MODE off | shadow (default off; any other value, enforce included, reads as shadow): this version
records findings and never refuses a release, since the deliverable names its permit by choice and nothing yet binds a
permit to the contract. A contract milestone's deliverable may name the permit the machine worked under and the weights
hash the machine reported:

    deliverable.physical = {"permit_id": <int>, "weights_sha256": "<64 hex>"}

At the release, against a permit that certified a model (its certified_weights_sha256 caveat, services/physical_caveats):
`mismatch` (another hash), `unreported` (none named) and `permit_unknown` (no such permit) are findings. Shadow records each
(the log, a counter, the contract's own event list) and the release goes on. A deliverable that names no permit, and a
permit that certifies no model, are not checked.

The proxy is the first check (it refuses to send work to a machine reporting another hash); this one is the
settlement's. A reported hash is the machine's word, not an attestation: only attestation shows what runs (phase 2).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_COUNTS: Dict[str, int] = {}

try:
    from prometheus_client import Counter as _Counter
    WEIGHTS_FINDINGS = _Counter("registry_physical_weights_findings_total",
                                "Milestone releases checked against their permit's certified weights, by mode and finding",
                                ["mode", "finding"])
except Exception:  # pragma: no cover
    WEIGHTS_FINDINGS = None


def mode() -> str:
    v = (os.getenv("PHYSICAL_WEIGHTS_MODE", "off") or "off").strip().lower()
    return v if v in ("off", "shadow") else "shadow"


def _count(m: str, finding: str) -> None:
    _COUNTS[f"{m}:{finding}"] = _COUNTS.get(f"{m}:{finding}", 0) + 1
    if WEIGHTS_FINDINGS is not None:
        try:
            WEIGHTS_FINDINGS.labels(mode=m, finding=finding).inc()
        except Exception:  # noqa: BLE001
            pass


async def finding(db: Any, deliverable: Any) -> Optional[Dict[str, Any]]:
    """None when there is nothing to check, else {finding, permit_id, certified?, reported?} where finding is ok,
    mismatch, unreported or permit_unknown."""
    if isinstance(deliverable, str):
        import json
        try:
            deliverable = json.loads(deliverable)
        except ValueError:
            return None
    phys = deliverable.get("physical") if isinstance(deliverable, dict) else None
    if not isinstance(phys, dict) or phys.get("permit_id") is None:
        return None
    try:
        permit_id = int(phys["permit_id"])
    except (TypeError, ValueError):
        return {"finding": "permit_unknown", "permit_id": None}
    caveats = (await db.execute(text("SELECT caveats FROM agent_capability_tokens WHERE id = :i"),
                                {"i": permit_id})).scalar()
    if caveats is None:
        return {"finding": "permit_unknown", "permit_id": permit_id}
    certified = (caveats or {}).get("certified_weights_sha256")
    if not certified:
        return None
    reported = phys.get("weights_sha256")
    if not isinstance(reported, str) or not _HEX64.match(reported.lower()):
        return {"finding": "unreported", "permit_id": permit_id, "certified": certified}
    return {"finding": "ok" if reported.lower() == certified else "mismatch", "permit_id": permit_id,
            "certified": certified, "reported": reported.lower()}


async def release_gate(db: Any, cid: str, seq: int, milestone: Optional[Dict[str, Any]], actor_did: str) -> None:
    """At a contract milestone's release, before the claim. Records a finding; never refuses in this version."""
    m = mode()
    if m == "off" or not milestone:
        return
    f = await finding(db, milestone.get("deliverable"))
    if f is None:
        return
    _count(m, f["finding"])
    if f["finding"] == "ok":
        return
    logger.warning("[PHYSICAL-WEIGHTS] %s contract %s milestone %s: %s (permit %s)", m, cid, seq, f["finding"],
                   f.get("permit_id"))
    from agentvault_registry.services import contract_settlement as cs
    await cs.audit(db, cid, await cs.next_seq(db, cid), "physical_weights_" + f["finding"], actor_did,
                   {"seq": seq, "mode": m, **{k: v for k, v in f.items() if k != "finding"}})
