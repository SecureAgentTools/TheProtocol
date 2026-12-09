"""V0683 83-PH: a refusal whose problem type is named by the code that raises it, not by its status code.

errors.http_exception_handler types an HTTPException by its status (403 is `forbidden`). A suspended or revoked agent's
refusal (admission, security.admit_agent; the token endpoint, routers/auth_secure) carries its own type instead:
`https://docs.theprotocol.cloud/errors/agent_suspended` and `.../errors/agent_revoked`. A client (the proxy's park loop,
any SDK) reads the type and never parses the detail text. Both are answered only to a caller that proved the agent's
token or its secret (the token endpoint checks the secret first), or its pinned evidence key (services/evidence_anchors).
"""
from __future__ import annotations

import re
from typing import Dict, Optional

from fastapi import HTTPException

AGENT_SUSPENDED = "agent_suspended"
AGENT_REVOKED = "agent_revoked"
_TYPE = re.compile(r"^[a-z][a-z_]{0,39}$")


class TypedRefusal(HTTPException):
    def __init__(self, status_code: int, detail: str, error_type: str, headers: Optional[Dict[str, str]] = None):
        if not _TYPE.match(error_type):
            raise ValueError("an error type is lower-case letters and underscores, at most 40")
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error_type = error_type


def type_of(exc: object) -> Optional[str]:
    """The type an exception names for itself, or None (a malformed one counts as none)."""
    t = getattr(exc, "error_type", None)
    return t if isinstance(t, str) and _TYPE.match(t) else None


def agent_state(status: str, detail: str) -> TypedRefusal:
    """The 403 for an agent that is suspended or revoked, typed by its state."""
    return TypedRefusal(403, detail, AGENT_REVOKED if status == "revoked" else AGENT_SUSPENDED)
