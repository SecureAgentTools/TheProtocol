"""89-MT14 (helper, not a test file): the values a refusal row's ${...} placeholders are given, with no side effects.

mcp_refusal_row_survey.py runs in a process of its own (it loads the request survey, which replaces httpx's send for
the whole process); a test that only needs these values imports them from here and loads nothing else.
"""
from __future__ import annotations

import re

PLACEHOLDER = re.compile(r"\$\{[a-z_]+\}")
FILL = "11111111-1111-4111-8111-111111111111"
# the agent the survey signs in as; ${sentinel_did} is that agent, as on a live run, where a tier 2 row signs in as the sentinel
# (a tool that refuses to act for another agent than the caller, 89-CS, sees itself)
CALLER = "did:theprotocol:refusal-row"


def filled(value):
    """A row's arguments with each ${...} given a value of the right shape: a number where the name says an id of a row."""
    if isinstance(value, dict):
        return {k: filled(v) for k, v in value.items()}
    if isinstance(value, list):
        return [filled(v) for v in value]
    if isinstance(value, str) and PLACEHOLDER.search(value):
        if "developer_id" in value:
            return "1"
        if value == "${sentinel_did}":
            return CALLER
        return PLACEHOLDER.sub(lambda m: f"did:theprotocol:{FILL}" if "did}" in m.group(0) else FILL, value)
    return value
