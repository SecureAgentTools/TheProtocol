"""V0685 85-SR: SLASH_ATTESTATION_MODE, the mode of the attestation reduction of a slash (off, shadow, enforce).

A dispute may cite the defendant's attestations; crud/attestation computes what they take off its slash.
- off: no attestation is read and nothing is recorded; a slash is what it always was.
- shadow (the default): where a slash is decided (a local ruling, and the defendant's home on a cross-registry slash
  request) the reduction is computed and recorded beside the slash, and nothing moves differently.
- enforce: the reduction is taken off the slash before anything moves.
An unknown value reads as shadow, so a mistyped value applies nothing. Read on every call: a recreate with a new value
takes effect without a code change.
"""
from __future__ import annotations

import os

MODES = ("off", "shadow", "enforce")


def slash_attestation_mode() -> str:
    """The frame's mode: off, shadow or enforce; unset reads shadow, and so does any other value."""
    value = (os.environ.get("SLASH_ATTESTATION_MODE", "shadow") or "shadow").strip().lower()
    return value if value in MODES else "shadow"
