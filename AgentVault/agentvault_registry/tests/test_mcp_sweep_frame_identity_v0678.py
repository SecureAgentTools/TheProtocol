"""V0678 78-SK (Guild gwo_2265d31bb34bd0596da41e8e): the MCP lifecycle sweep never rotates a registry's signing key.

V0677's sweep (run 8fa5bc3539254336, sbx-alpha's console) read theprotocol_rotateRegistrySigningKey healthy: the tool had no contract,
so the admin pass made its default call with no arguments, and it rotated Sandbox Alpha's registry signing key (its answer read
rotation_seq 232: once a sweep). Peers that cache a signer's key refuse its signatures until they fetch it again (§PEERKEYROT).
backfillPullTokens had the same shape: no contract, a default call, and on a frame with an operator lacking a pull token it would
mint one the sweep then throws away.

The rule, in the contracts (api_tests/contracts/mcp_contracts.py): every tool that is not read-only and whose name speaks of the
frame's identity, keys or licence is classified, and the classification binds:
  - FRAME_IDENTITY_NEVER_CALLED: a contract whose skip_reason says why (the admin pass reads it before any call: test_admin_sweep_
    honours_skip_reason) and, for an admin tool, the admin lifecycles' never-invoke list too; the row reads NOT MEASURED;
  - FRAME_IDENTITY_REFUSAL_ONLY: probed only for a named refusal (a target that does not exist, bytes the route refuses);
  - FRAME_IDENTITY_NOT_THE_FRAMES: changes a principal's own key, never the frame's, or renews what SPIRE renews anyway (with why).
A tool added under such a name fails here until it is classified.
"""
from __future__ import annotations

import re

from agentvault_registry.api_tests.contracts import mcp_admin_lifecycles as L
from agentvault_registry.api_tests.contracts import mcp_contracts as C
from agentvault_registry.mcp import server, server_admin

ROTATE = "theprotocol_rotateRegistrySigningKey"
IDENTITY_WORDS = re.compile(r"(signingkey|licen[cs]e|pulltoken|registrycard|svid|spire|jwks|trustdomain|credentials|attestationkey)", re.I)
ADMIN = {t["name"] for t in server_admin.ADMIN_TOOL_SCHEMAS}


def _candidates() -> set:
    """Every tool, public or admin, that is not read-only and whose name speaks of the frame's identity, keys or licence."""
    out = set()
    for t in list(server.ALL_TOOL_SCHEMAS) + list(server_admin.ADMIN_TOOL_SCHEMAS):
        if IDENTITY_WORDS.search(t["name"]) and (t.get("annotations") or {}).get("readOnlyHint") is not True:
            out.add(t["name"])
    return out


def _admin_default_call_batch() -> set:
    """The admin tools the sweep's admin pass may call: every one whose contract carries no skip_reason (the pass reads it before
    any call). The admin lifecycles' never-invoke list does NOT keep a tool out of this batch: it records a skip only when a
    lifecycle's own probe list reaches the tool (mcp_admin_lifecycles: `if tool in _LIFECYCLE_NEVER_INVOKE` inside that loop), so a
    tool no lifecycle lists still gets the admin pass's default call. Only the contract binds here."""
    return {n for n in ADMIN if not C.get_contract(n).skip_reason}


def test_the_sweeps_call_batch_does_not_hold_the_rotate_tool():
    assert ROTATE not in _admin_default_call_batch()


def test_every_identity_tool_is_classified_once():
    classes = (set(C.FRAME_IDENTITY_NEVER_CALLED), set(C.FRAME_IDENTITY_REFUSAL_ONLY), set(C.FRAME_IDENTITY_NOT_THE_FRAMES))
    union = set().union(*classes)
    assert sum(len(c) for c in classes) == len(union), "a tool sits in two classes"
    assert union == _candidates(), {"unclassified": sorted(_candidates() - union), "no longer a tool": sorted(union - _candidates())}


def test_a_tool_that_changes_the_frames_identity_is_never_called():
    for name, why in C.FRAME_IDENTITY_NEVER_CALLED.items():
        c = C.get_contract(name)
        assert c.skip_reason and why in c.skip_reason, name
        if name in ADMIN:                                         # the rows this rule writes (a public one keeps its older wording)
            assert c.skip_reason == "NOT MEASURED: " + why, name
            assert name in L._LIFECYCLE_NEVER_INVOKE and name not in _admin_default_call_batch(), name


def test_a_refusal_only_tool_is_only_ever_probed_for_a_named_refusal():
    for name in C.FRAME_IDENTITY_REFUSAL_ONLY:
        c = C.get_contract(name)
        assert not c.skip_reason and str(c.expect_status).startswith("error") and c.expect_error_message_contains, name


def test_every_exempt_tool_says_why():
    for name, why in C.FRAME_IDENTITY_NOT_THE_FRAMES.items():
        assert isinstance(why, str) and len(why) > 40, name
