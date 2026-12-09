"""V0683 83-PB: PHYSICAL_PROFILES_MODE, the frame switch for the physical profile extension (off, shadow, on).

The source default is off and byte-inert: no card is checked, no discovery parameter is read, no route answers but the
same 404. shadow checks a card's extension and reports what on would refuse, without refusing, and serves the read
routes and the discovery filters; on refuses a card whose extension fails its check. An unknown value reads as off: a
mistyped value changes nothing. Read on every call, so a recreate with a new value takes effect without a code change.
"""
from __future__ import annotations

import os

MODES = ("off", "shadow", "on")


def physical_profiles_mode() -> str:
    """The frame's mode: off, shadow or on; any other value reads as off."""
    value = (os.environ.get("PHYSICAL_PROFILES_MODE", "off") or "off").strip().lower()
    return value if value in MODES else "off"
