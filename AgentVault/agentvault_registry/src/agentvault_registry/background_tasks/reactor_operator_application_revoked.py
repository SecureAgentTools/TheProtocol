"""
Reactor: OperatorApplicationRevoked → peer_registries cascade
==============================================================
Closes the cascade gap discovered 2026-04-28: when the revoke endpoint is
called for an operator that had NO federation_license issued (a "phantom"
operator administratively approved on a frame but never provisioned), the
existing FederationLicenseSuspended emission path was gated on
`if fed_license:` and skipped, leaving zero events in EventStore and zero
cascade — peer_registries entries remained ACTIVE despite the operator
being marked revoked in operator_applications.

This reactor subscribes to the new `OperatorApplicationRevoked` event
(emitted unconditionally by the revoke endpoint) and:
  1. Looks up the deciding network's peer_registries row of that operator_name
  2. UPDATEs its status to INACTIVE if currently ACTIVE
  3. Emits PeerRegistryDeactivated for downstream consumers
  4. Dispatches a webhook for `operator.application_revoked`

Idempotent: if the peer is already INACTIVE, the UPDATE is a no-op and the
PeerRegistryDeactivated emission is skipped.

Authority safeguards (V0691 90-SM):
  - An operator's end is the word of its own network: a row counts only when
    its name is the event's operator_name, its trust domain is the deciding
    network's and it is no network's own row. No such row: log + skip, better
    than touching the wrong row.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select, update

from ..database import AsyncSessionLocal
from ..event_emitter import get_event_emitter
from ..identifiers import without_act_words
from ..models import PeerRegistry
from ..services.agent_home import row_trust_domain
from ..services.federation_license_gate import network_of
from ..services.federation_licence import local_trust_domain, normalize_trust_domain
from .reactor_base import EventStoreReactor
from .reactor_helpers import dispatch_webhook_event

logger = logging.getLogger(__name__)


async def _the_operators_row(db, name: str, network: str) -> Optional[PeerRegistry]:
    """The row under `name` when it stands for an operator of `network`, else None."""
    row = (await db.execute(select(PeerRegistry).where(PeerRegistry.name == name))).scalar_one_or_none()
    if row is None or normalize_trust_domain(row_trust_domain(row)) != network or await network_of(db, row):
        return None
    return row


class OperatorApplicationRevokedReactor(EventStoreReactor):
    event_type = "OperatorApplicationRevoked"
    leader_key = "reactor_operator_application_revoked"
    name = "OperatorApplicationRevoked"
    reads_foreign = True  # 87-ES2: a revoked operator's peer row is made inactive here, on its own network's word

    async def handle_event(self, event_data: dict) -> None:
        operator_name = event_data.get("operator_name")
        operator_did = event_data.get("operator_did")
        had_license = event_data.get("had_license", False)
        application_id = event_data.get("application_id")

        if not operator_name:
            logger.debug(
                f"[Reactor:{self.name}] event missing operator_name (app_id={application_id}) — skipping"
            )
            return
        # §OPPROV (2026-09-27): the peer row is matched by NAME, and names were never unique. An application that does
        # not hold its name (never activated, or another live application holds it) is not the owner of the row named
        # like it: revoking a refused duplicate must not take the live operator's federation peer down. Events from
        # before the field carry no key and cascade as they always did.
        if event_data.get("name_holder") is False:
            logger.info(
                f"[Reactor:{self.name}] app_id={application_id} does not hold the name {operator_name}: the peer row "
                f"named like it belongs to another application — no cascade"
            )
            return

        # V0691 90-SM: the deciding network is the copy's sender, else this registry's own (an operator's registry reads
        # its parent's store and has the parent's trust domain)
        network = normalize_trust_domain(event_data.get("_foreign_frame_id")) or local_trust_domain()
        async with AsyncSessionLocal() as db:
            peer = await _the_operators_row(db, operator_name, network)

            if peer is None:
                logger.info(
                    f"[Reactor:{self.name}] no row of an operator {operator_name} of the network {network} "
                    f"(no cascade needed). "
                    f"app_id={application_id} had_license={had_license}"
                )
                if event_data.get("_foreign_frame_id"):     # V0691 90-SM: such a copy says nothing here, to nobody
                    return
            elif peer.status == "INACTIVE":
                logger.info(
                    f"[Reactor:{self.name}] peer={operator_name} already INACTIVE — cascade idempotent."
                )
            else:
                prior_status = peer.status
                peer_id = peer.id
                await db.execute(
                    update(PeerRegistry)
                    .where(PeerRegistry.id == peer_id)
                    .values(
                        status="INACTIVE",
                        deactivated_reason="operator_revoked",  # guard-set
                        deactivated_at=datetime.now(timezone.utc),
                    )
                )
                await db.commit()
                logger.warning(
                    f"[Reactor:{self.name}] CASCADE peer={operator_name} "
                    f"status={prior_status} -> INACTIVE (operator revoked, "
                    f"had_license={had_license})"
                )

                # Emit PeerRegistryDeactivated (mirrors the existing
                # FederationLicenseSuspended path's downstream effects so
                # webhook subscribers see the same event shape regardless of
                # which revoke trigger fired).
                try:
                    await get_event_emitter().emit(
                        event_type="PeerRegistryDeactivated",
                        aggregate_id=f"peer_registry:{peer_id}",
                        aggregate_type="PeerRegistry",
                        data={
                            "peer_id": peer_id,
                            "peer_name": operator_name,
                            "operator_did": operator_did,
                            "prior_status": prior_status,
                            "trigger": "OperatorApplicationRevoked",
                            "had_license": had_license,
                            "deactivated_at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                except Exception as exc:
                    logger.warning(
                        f"[Reactor:{self.name}] PeerRegistryDeactivated emit failed for {operator_name}: {exc}"
                    )

        # Webhook fan-out for developers subscribed to operator lifecycle. An event
        # of this registry's own store is sent with or without a row (application-only
        # revokes too); a copy only where it found its sender's operator.
        await dispatch_webhook_event(
            event_type="operator.application_revoked",
            event_data=without_act_words(self.event_type, event_data),   # V0687 87-EV: to every subscriber
            source_label=self.name,
        )


_instance: Optional[OperatorApplicationRevokedReactor] = None


async def start() -> None:
    global _instance
    if _instance is None:
        _instance = OperatorApplicationRevokedReactor()
    await _instance.start()


async def stop() -> None:
    global _instance
    if _instance is not None:
        await _instance.stop()
        _instance = None
