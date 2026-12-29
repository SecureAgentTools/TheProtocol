"""§MCPTEST30 (2026-10-01): one reading of a registry refusal for every MCP tool module.

An error result renders `Error: <error>` alone (the dispatcher drops every other key, §BATCH3), so a refusal whose
`error` said only "<route> returned HTTP 404" told its caller nothing: round 5 counted 47 tools answering so, among them
transfers, payments, stakes and contract milestones. `http_refusal` keeps that text (contracts match on it) and appends
the route's own reason. No tool module is imported here, so every one of them can import this.
"""
from __future__ import annotations

import json
import re
from typing import Any

_WS = re.compile(r"\s+")


def said_beside(dd: dict) -> list:
    """What a refusal's dict says beside its message: what is still short, and when it opens."""
    parts = []
    blocking = (dd.get("progress") or {}).get("blocking") if isinstance(dd.get("progress"), dict) else None
    if blocking:
        parts.append(f"(still short on: {', '.join(map(str, blocking))})")
    for k in ("unlock_after", "unlocked_at"):
        if dd.get(k):
            parts.append(f"{k}={dd[k]}")
    return parts


def refusal_reason(r: Any) -> str:
    """The human reason a registry refusal carries, read out of its RFC 7807 body.

    A dict `detail` arrives JSON-encoded inside the string (errors.http_exception_handler), and a
    result dict carrying `error` renders as `Error: <error>` alone: the dispatcher drops every other
    key (§BATCH3). So a reason left in a side key reaches no caller; it has to be IN the error.
    """
    try:
        body = r.json()
    except ValueError:
        return (r.text or "")[:300]
    d = body.get("detail") if isinstance(body, dict) else None
    if isinstance(d, str):
        try:
            dd = json.loads(d)
        except ValueError:
            return d[:300]
        if not isinstance(dd, dict):
            return d[:300]
        parts = [str(dd.get("message") or "").strip(), *said_beside(dd)]
        return " ".join(p for p in parts if p)[:300] or d[:300]
    if isinstance(d, dict):
        return str(d.get("message") or d)[:300]
    return (r.text or "")[:300]


# V0690 90-MY: the payment gate's own sentences about a limit (security.enforce_agent_spend and the pack hold). A refusal that
# carries one of them names the tool that reads what is still possible; the tools' results say it here, in one place.
LIMIT_REFUSALS = (
    "Agent spend policy violation", "Org spend ceiling", "Capability caveat violation", "Delegation caveat violation",
    "could not settle this payment", "may pay only the receivers its owner named", "asks for an approval at or above",
    "'s approval threshold, ",
)
ASK_WHAT_MAY_I = "theprotocol_whatMayIDo shows what you may send now."


def names_the_limits(said: Any) -> Any:
    """`said`, with the tool that reads the limits named behind it where it is a refusal over one; anything else unchanged."""
    if not isinstance(said, str) or ASK_WHAT_MAY_I in said or not any(s in said for s in LIMIT_REFUSALS):
        return said
    said = said.rstrip()
    return f"{said}{'' if said[-1:] in '.!?' else '.'} {ASK_WHAT_MAY_I}"


def http_refusal(label: str, r: Any) -> str:
    """`<label> returned HTTP <code>`, then `: <the route's reason>` when its body carries one. A body that is not a
    reason (empty, or an HTML error page from a proxy) adds nothing: a reason is read, never invented."""
    head = f"{label} returned HTTP {getattr(r, 'status_code', '?')}"
    try:
        reason = _WS.sub(" ", refusal_reason(r) or "").strip()
    except Exception:  # noqa: BLE001
        reason = ""
    if not reason or reason.startswith("<"):
        return head
    return f"{head}: {reason[:300]}"
