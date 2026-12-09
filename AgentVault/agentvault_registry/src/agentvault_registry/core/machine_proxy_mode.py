"""V0683 83-PH: MACHINE_PROXY_MODE, the frame switch for the registry's side of machines behind a proxy (off, on).

The source default is off, and any value other than `on` reads as off. Off, nothing of it is taken, written or sent:
- evidence anchors (services/evidence_anchors): the status report's anchor is answered {taken: false, why: off} and the
  token-less route (POST /api/v1/evidence-anchors) answers 404; no anchor row and no key row is written;
- safe-park (services/safe_park): the owner cannot choose a park request, no park request is opened, announced or
  cleared, and the status report's answer names no state.
Retiring a key and reading the anchors and keys kept while it was on stay open. Read on every call, so a recreate with
a new value takes effect without a code change.
"""
from __future__ import annotations

import os


def machine_proxy_mode() -> str:
    """on or off (the default, and any other value)."""
    return "on" if (os.environ.get("MACHINE_PROXY_MODE", "off") or "off").strip().lower() == "on" else "off"


def machine_proxy_on() -> bool:
    return machine_proxy_mode() == "on"
