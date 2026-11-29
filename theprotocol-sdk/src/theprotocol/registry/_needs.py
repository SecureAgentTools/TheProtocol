"""What the offline checkers need beyond the SDK's base install (V0676 76-SK).

They verify Ed25519 signatures with the `cryptography` package, which the base install does not bring: a person who installs the SDK to run
`python -m theprotocol.registry.<checker>` gets one line naming what to add, never a traceback."""
from __future__ import annotations

VERIFY_HINT = "pip install 'theprotocol-sdk[verify]'"
MISSING = f"this check needs the cryptography package, which the plain install does not bring: {VERIFY_HINT}"


def cryptography_missing() -> bool:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: F401
    except ImportError:
        return True
    return False
