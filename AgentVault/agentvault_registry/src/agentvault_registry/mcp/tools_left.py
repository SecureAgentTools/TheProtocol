"""90-TL (V0691): eighteen tools left the MCP list; their routes stay as they are.

No MCP caller could use them: their routes take only another registry's federation identity or an operator's licence,
or nobody at all. Each left with its name, schema, handler, category, audit tier, route limits and the tester's
entries.

For this one release a call of one of the names, bare or `theprotocol_`-prefixed, is answered with one sentence: that the
tool has left the list, who its route is for, and what to use instead where there is something. The four doors that
resolve a tool name ask `left_sentence()` before they answer "not found": the public `tools/call` and
`_handle_tools_call` (mcp/server.py), the admin `tools/call` (mcp/server_admin.py), and the gateway's `invokeTool` and
`describeTools` (mcp/tools_gateway.py).

Removal item for V0692 (90-TL): delete this module and its four calls; the names are then unknown tools like any other.
tests/test_mcp_tools_left_90tl.py pins the sentence at every door and that none of the eighteen is listed again.
"""
from typing import Dict, Optional, Tuple

_PREFIX = "theprotocol_"

_PEER = "its route answers only another registry, which calls it with its own federation identity"
_LICENCE = "its route answers only a cloud operator, which calls it with its own licence"

# bare name -> (who its route is for, what to use instead or "")
LEFT: Dict[str, Tuple[str, str]] = {
    "blockFederationAgent": (_PEER, "an admin stops an agent of this registry with theprotocol_suspendAgent and a whole "
                                    "peer with theprotocol_quarantineRegistry"),
    "unblockFederationAgent": (_PEER, "an admin reinstates an agent of this registry with "
                                      "theprotocol_reinstateAgentEnforcement and a peer with theprotocol_liftQuarantine"),
    "crossTegBalanceSync": ("its route answers only another registry's ledger, which reports a credit it made", ""),
    "federationSyncRequest": (_PEER, "an admin starts a sync from this registry with theprotocol_triggerFederationSync"),
    "getFederationPolicyCompliance": (_PEER, "an admin reads it with theprotocol_getAdminFederationPolicyCompliance"),
    "getFederationSyncStatusDev": (_PEER, "an admin reads it with theprotocol_getFederationSyncStatus"),
    "listFederationAgentCards": (_PEER, "theprotocol_discoverAgents searches the agents and theprotocol_listAgentCards "
                                        "lists this registry's cards"),
    "listFederationRegistryCards": (_PEER, "theprotocol_discoverRegistries lists the registries this one knows"),
    "federationSlashRequest": ("its route answers only the registry where the dispute was decided, which calls it with "
                               "its own federation identity", ""),
    "federationSlashConfirmation": ("its route answers only the defendant's home registry, which calls it with its own "
                                    "federation identity", ""),
    "ironhandRegisterAgentProxy": ("its route answers only another registry's operator, which calls it with its own "
                                   "federation identity", "an admin enrols an agent of this registry with "
                                                          "theprotocol_ironhandEnrollAgent"),
    "ironhandDeleteAgentProxy": ("its route answers only another registry's operator, which calls it with its own "
                                 "federation identity", "an admin revokes an agent of this registry with "
                                                        "theprotocol_ironhandRevokeAgent"),
    "federationCliAudit": ("its route answers only an operator's command line tool, which sends its own licence", ""),
    "cloudOperatorSelfRestart": (_LICENCE, "a frame's admin uses theprotocol_restartCloudOperatorService and the "
                                           "operator theprotocol_operatorPortalSelfRestart"),
    "getCloudOperatorSelfLogs": (_LICENCE, "a frame's admin uses theprotocol_getCloudOperatorLogs and the operator "
                                           "theprotocol_operatorPortalSelfLogs"),
    "listPublicOperatorApplications": ("this registry keeps no public list of operator applications",
                                       "an admin lists them with theprotocol_listAdminOperatorApplications"),
    "submitOnboardRegister": ("its route is switched off for good", "theprotocol_createAgent makes an agent"),
    "resolveTegDispute": ("who may resolve a TEG dispute through the registry is not decided yet", ""),
}


def left_sentence(name: object) -> Optional[str]:
    """The one sentence for a tool that left the list, or None for any other name."""
    if not isinstance(name, str):
        return None
    bare = name[len(_PREFIX):] if name.startswith(_PREFIX) else name
    hit = LEFT.get(bare)
    if hit is None:
        return None
    who, instead = hit
    return f"{_PREFIX}{bare} has left the list of tools: {who}" + (f"; {instead}." if instead else ".")
