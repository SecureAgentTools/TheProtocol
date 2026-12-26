"""V0688 87-FU2: which events name the account that acted by its id, and which registry wrote them.

An event about an administrator's act on an account, an agent or a registry names the account that acted by its id, in a field of its
own (ACTOR_FIELD), and carries no address. The id is the number of an account of the registry that WROTE the event. A cloud operator
writes its events into its parent's store, and the store returns an event as it holds it (id, type, aggregate, data, metadata,
timestamp, version, source_service, idempotency key, seq): nothing in that answer says which registry wrote it. So the emitter puts
its own identity into the data of these events (WRITER, `own_writer_id`), and a reader takes the id for an account of its own
registry only when the event names THIS registry as its writer. Any other event is shown with the id and its writer, never with an
address of an account here that happens to carry the same number.

This module imports nothing from the registry: the emitter and the readers both use it.
"""
from __future__ import annotations

import os
from typing import Dict

WRITER = "writer_registry"

# the field of each event type that names the account that acted (an administrator's own act on an account or an agent is
# `actor_developer_id`)
ACTOR_FIELD: Dict[str, str] = {
    **{t: "actor_developer_id" for t in (
        "AdminBulkRefreshCards", "AgentCredentialsRotated", "AgentHardDeleted", "AgentMtlsEnrolled", "AgentOwnershipTransferred",
        "AgentSuspended", "DeveloperAdminFlagsChanged", "DeveloperDeleted", "DeveloperForceEmailVerify",
        "DeveloperForcePasswordReset", "DeveloperReinstated", "DeveloperRevokeApiKeys", "DeveloperSuspended",
        "ProvisioningGifted", "CommandCenterProbe", "CommandCenterAction", "OperatorRenamed")},
    "AgentMtlsRevoked": "revoked_by_developer_id",
    "RegistryQuarantineLifted": "lifted_by_developer_id",
    "FundingRequestApproved": "approved_by_developer_id",
    "AgentSigningKeyRotated": "rotated_by_developer_id",
    "PeerSlashConfigUpdated": "updated_by_developer_id",
    "AgentCredentialReset": "reset_by_developer_id",
}


def own_writer_id() -> str:
    """This registry as an event names it as its writer: the registry's name and its trust domain ('' when the registry has no name,
    and then it is never taken for the writer of anything). A frame and each of its operators have names of their own."""
    name = (os.getenv("REGISTRY_NAME") or "").strip()
    domain = (os.getenv("SPIRE_TRUST_DOMAIN") or "").strip().lower()
    if not name:
        return ""
    return f"{name}@{domain}" if domain else name


def stamped(event_type: str, data):
    """`data` of an event of one of these types with this registry as its writer; any other event, and an event that has a writer
    already, as it is."""
    if event_type not in ACTOR_FIELD or not isinstance(data, dict) or data.get(WRITER):
        return data
    me = own_writer_id()
    return {**data, WRITER: me} if me else data
