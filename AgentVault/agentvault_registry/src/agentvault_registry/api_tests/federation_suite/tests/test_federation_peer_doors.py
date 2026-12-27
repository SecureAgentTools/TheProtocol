"""89-MT5: the peers' write routes that no other row of the suite drives, one row each (peer_door_probe.py).

Their MCP tools can only be refused, since a tool caller carries no peer identity. Each row says who gets in: sandbox-B's
registry with its own certificate is admitted and its unreadable body refused; a caller with no certificate is turned away.
The CLI audit route opens to an operator's licence alone, so its row says a certificate is not enough.
"""
from __future__ import annotations

from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.peer_door_probe import peer_door_row
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, FederationTestRig

_PROBE_DID = "did:theprotocol:peer-door-probe"
_DOORS = (
    ("slash_request", "/api/v1/federation/disputes/slash-request", "disputes"),
    ("sync_request", "/api/v1/federation/sync-request", "sync"),
    ("block_agent", f"/api/v1/federation/admin/agents/{_PROBE_DID}/block", "blocklist"),
    ("unblock_agent", f"/api/v1/federation/admin/agents/{_PROBE_DID}/unblock", "blocklist"),
    ("cross_teg_balance_sync", "/api/v1/teg/cross-teg-balance-sync", "balance-sync"),
    ("register_agent_proxy", "/api/v1/federation/ironhand/register-agent-proxy", "ironhand"),
    ("delete_agent_proxy", "/api/v1/federation/ironhand/delete-agent-proxy", "ironhand"),
    ("cli_audit", "/api/v1/federation/cli-audit", "licence"),
)


def _row(key: str, path: str, tag: str):
    @federation_test(
        name=f"peer_door_{key}",
        category="federation_discovery",
        budget_sec=90.0,
        severity="medium",
        requires=["sandbox-A", "sandbox-B"],
        tags=["peer-door", tag, "mtls", "read-only"],
    )
    async def test(rig: FederationTestRig) -> AssertionResult:
        return await peer_door_row(rig, path, path.replace(_PROBE_DID, "{did}"), licence_only=tag == "licence")
    test.__doc__ = f"Who gets into {path.replace(_PROBE_DID, '{did}')}: a peer registry, never a stranger."
    test.__name__ = test.__qualname__ = f"test_peer_door_{key}"
    return test


for _key, _path, _tag in _DOORS:
    globals()[f"test_peer_door_{_key}"] = _row(_key, _path, _tag)
