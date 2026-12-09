"""V0683 83-PH: COMPUTE_WORKLOADS_MODE, the frame switch for the compute workload extension (off, shadow, on).

The source default is off and byte-inert. shadow checks a card's extension and reports what on would refuse, without
refusing; on refuses. An unknown value reads as off: a mistyped value changes nothing. The agreed test `tolerance`
(services/acceptance_tolerance) is agreed and checked under shadow and on, and gates a payout only under on. Read on
every call, so a recreate with a new value takes effect without a code change.
"""
from __future__ import annotations

import os

MODES = ("off", "shadow", "on")


def compute_workloads_mode() -> str:
    """The frame's mode: off, shadow or on; any other value reads as off."""
    value = (os.environ.get("COMPUTE_WORKLOADS_MODE", "off") or "off").strip().lower()
    return value if value in MODES else "off"
