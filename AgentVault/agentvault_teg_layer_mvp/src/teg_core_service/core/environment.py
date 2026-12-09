"""The TEG's deployment environment: ENVIRONMENT unset or empty means production.

The registry reads REGISTRY_ENVIRONMENT the same way (core/registry_environment.py: unset or empty is "production";
otherwise the value, spaces trimmed). Both settings classes (core/config.py and core/secure_config.py) read ENVIRONMENT
through environment_from, so every development branch of the TEG (admin impersonation, the test faucet, /docs, the
production checks of the configuration at boot, the boot failures that are only logged) runs only where ENVIRONMENT
says development.
"""
from __future__ import annotations

from typing import Any

DEFAULT = "production"


def environment_from(value: Any) -> str:
    """ENVIRONMENT as the TEG reads it: unset or empty is "production"; otherwise the value, spaces trimmed."""
    return ("" if value is None else str(value)).strip() or DEFAULT
