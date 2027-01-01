"""87-ES2: WHICH REACTORS READ A PEER'S COPY OF AN EVENT, and what happens to a copy a reactor did not ask for.

The event store used to keep every event of every peer for ever; with `CROSS_FRAME_COPY_MODE=read` it copies only the types somebody on this
network reads (`agentvault-event-store/src/foreign_copy_types.json`, made by `scripts/foreign_copy_list.py` from the declarations tested here).
A reactor declares `reads_foreign = True` when its work on a peer's copy is something this network's state or people need. A reactor that does not
say so is NOT handed a peer's copy, in either copy mode (the registry cannot see the store's mode, and the mode must not change what a reactor
does): the copy is counted per reactor and event type (status `foreign_copy_withheld`, Prometheus `reactor_foreign_copy_withheld_total`, one log
line per reactor and type), so a table that is wrong shows on the sandbox before production.

THE TABLE below holds every reactor, its answer, and the line of the code that says why. It is the thing to read first in the independent read.

  * a new reactor fails `test_the_table_lists_every_reactor` until it has a row (an unlisted reactor would read a copy on `all` today and,
    unlisted in the type list, go blind on `read` tomorrow);
  * a reactor that changes its answer in code fails `test_each_reactor_answers_as_the_table_says` until the row says so too;
  * a row whose line moved or went fails `test_each_anchor_is_a_line_of_the_code` until somebody reads the code again and re-points the row.

A reactor may be written anywhere in the package; the discovery is by syntax (every class that derives from EventStoreReactor, transitively), not by
the files this test happens to import.
"""
from __future__ import annotations

import ast
import importlib
import logging
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

import agentvault_registry
from agentvault_registry.background_tasks import reactor_base, reactor_poller
from agentvault_registry.background_tasks.reactor_base import EventStoreReactor

PKG = Path(agentvault_registry.__file__).resolve().parent

# (class, reads a peer's copy?, file under agentvault_registry/, a line of that file that shows why, in words)
TABLE: List[Tuple[str, bool, str, str, str]] = [
    ('CrossFrameInitiatedReactor', True, 'background_tasks/reactor_cross_frame_initiated.py',
     'if target_frame != local_frame:',
     'credits the receiver here for a transfer a peer started; acts on the copy when the peer names this frame as target'),
    ('CrossFrameSettledReactor', True, 'background_tasks/reactor_cross_frame_settled.py',
     'if source_frame != local_frame:',
     "settles a transfer this frame started, from the receiving peer's event"),
    ('CrossFrameRefundedReactor', True, 'background_tasks/reactor_cross_frame_refunded.py',
     'if target_frame != local_frame:',
     'reverses a credit made here when the sending peer refunded the transfer'),
    ('FxArrivalsReactor', True, 'background_tasks/reactor_fx_arrivals.py',
     'sender = event_data.get("_foreign_frame_id")',
     'files who paid a payment that arrived here through the exchange; only the paying network says it, so only the copy is read'),
    ('FxSwapSettledTrustReactor', True, 'background_tasks/reactor_peer_trust_observed.py',
     'foreign_from = d.get("_foreign_frame_id")',
     "a settlement with a peer, as the peer's store holds it, is one observation of that peer's trust"),
    ('CrossFrameSettledTrustReactor', True, 'background_tasks/reactor_peer_trust_observed.py',
     'foreign_from = d.get("_foreign_frame_id")',
     "a settlement with a peer, as the peer's store holds it, is one observation of that peer's trust"),
    ('CrossRegistryCompletedTrustReactor', True, 'background_tasks/reactor_peer_trust_observed.py',
     'foreign_from = d.get("_foreign_frame_id")',
     "a settlement with a peer, as the peer's store holds it, is one observation of that peer's trust"),
    ('AdminBroadcastSentReceived', True, 'background_tasks/reactor_admin_broadcast_received.py',
     'if source_frame == LOCAL_FRAME:',
     "a peer's admin broadcast reaches this frame's admins only as the copy"),
    ('AdminBroadcastEditedReceived', True, 'background_tasks/reactor_admin_broadcast_received.py',
     'if source_frame == LOCAL_FRAME:',
     "a peer's admin broadcast reaches this frame's admins only as the copy"),
    ('AdminBroadcastRetractedReceived', True, 'background_tasks/reactor_admin_broadcast_received.py',
     'if source_frame == LOCAL_FRAME:',
     "a peer's admin broadcast reaches this frame's admins only as the copy"),
    ('PeerRegistryDeactivatedReactor', True, 'background_tasks/reactor_peer_deactivated.py',
     'result = await _remove_partner_on_teg(teg_id, source_label=self.name)',
     "removes the partner named by teg_id on this frame's TEG when a peer network decided it about its own operator (services/partner_removal)"),
    ('FederationLicenseSuspendedReactor', True, 'background_tasks/reactor_federation_license_suspended.py',
     'result = await remove_partner_on_teg(teg_id, source_label=self.name)',
     "removes the partner named by teg_id on this frame's TEG when a peer network decided it about its own operator (services/partner_removal)"),
    ('RegistryQuarantinedReactor', True, 'background_tasks/reactor_registry_quarantined.py',
     'result = await remove_partner_on_teg(teg_id, source_label=self.name)',
     "removes the partner named by teg_id on this frame's TEG when a peer network decided it about its own operator (services/partner_removal)"),
    ('OperatorApplicationRevokedReactor', True, 'background_tasks/reactor_operator_application_revoked.py',
     'peer = await _the_operators_row(db, operator_name, network)',
     "makes the peer row of that operator name inactive here when the operator's own network revoked it (the sender's trust domain, never a network's own row)"),
    ('FrameFederationRevokedReactor', True, 'background_tasks/reactor_frame_federation_revoked.py',
     'event_type="frame_federation.revoked",',
     'sends the frame_federation.revoked webhook when a peer revoked a federation; only a notice, but the type is on the live socket list for exactly this (a peer\'s revoke reaches here only as the copy)'),
    ('ContractMirroredReactor', True, 'background_tasks/reactor_contract_mirrored.py',
     'wrote = await xf.upsert_replica(db, env, verified=True)',
     "a contract mirrored from its home registry (the event, or the home's own verified copy of the same step) is stored here as a "
     'signature-verified replica'),
    ('FederationPolicyUpdatedReactor', True, 'background_tasks/reactor_federation_policy_updated.py',
     'poller = get_compliance_poller()',
     "a peer's policy update starts this frame's compliance re-poll of that peer"),
    ('AgentSuspendedReactor', True, 'background_tasks/reactor_agent_suspended.py',
     'result = await block_agent_on_teg(',
     "a peer's suspension of one of its own agents blocks it on this frame's TEG; the copy is not passed on"),
    ('AgentReinstatedReactor', True, 'background_tasks/reactor_agent_reinstated.py',
     'result = await unblock_agent_on_teg(',
     "a peer's reinstatement of one of its own agents lifts that block here; the copy is not passed on"),
    ('TransferPushReactor', True, 'background_tasks/reactor_push_notify.py',
     'if not await any_transfer_subscribers():',
     "tells a subscribed device about a transfer to its agent, also when only a peer's store holds the event"),
    ('CanaryTokensTransferredReactor', True, 'background_tasks/reactor_canary_validator.py',
     'field="tokens_xfer_seen_iso"',
     "the canary's own check reads the copy of what it sent across frames"),
    ('CanaryCrossFrameInitiatedReactor', True, 'background_tasks/reactor_canary_validator.py',
     'field="cf_initiated_seen_iso"',
     "the canary's own check reads the copy of what it sent across frames"),
    ('CanaryCrossFrameSettledReactor', True, 'background_tasks/reactor_canary_validator.py',
     '"cf_settled_remote_seen_iso"',
     "the canary's own check reads the receiver's settle as a copy"),
    ('CanaryCrossFrameRefundedReactor', True, 'background_tasks/reactor_canary_validator.py',
     'field="cf_refunded_seen_iso"',
     "the canary's own check reads the copy of what it sent across frames"),
    ('CanaryTransactionFeeCollectedReactor', False, 'background_tasks/canary_judge.py',
     'the canary judge gates only on TT',
     'the canary judge gates only on TokensTransferred; the fee stamp is an opportunistic latency figure (canary_judge.py, seen_iso_keys)'),
    ('PaymentReceivedReactor', False, 'background_tasks/reactor_payment_received.py',
     'if event_data.get("_foreign_frame_id"):',
     "drops a peer's copy itself: a credit to one of our agents is recorded on our own store"),
    ('BalanceSyncReactor', True, 'background_tasks/eventstore_balance_sync.py',
     'await _sync_all((event_data.get("from", ""), event_data.get("to", "")))',
     "re-reads the balances of two DIDs from this frame's TEG; TRUE because with the TEG balance outbox off a peer's transfer is the only event that names a local receiver of an async cross-frame transfer (adds no type: TokensTransferred is on the list for the push and the canary)"),
    ('LedgerBalanceSyncReactor', False, 'background_tasks/eventstore_balance_sync.py',
     'str(e.get("agent_did", "")) for e in entries if isinstance(e, dict)',
     "re-reads the balances of the DIDs of a ledger event from this frame's TEG; a peer's agents are not on it"),
    ('FederationLicenseReinstatedReactor', False, 'background_tasks/reactor_federation_license_reinstated.py',
     'foreign = event_data.get("_foreign_frame_id")',
     "skips a peer's copy itself: re-adding a TEG partner is a grant of trust this frame makes for itself"),
    ('FrameFederationEstablishedReactor', False, 'background_tasks/reactor_frame_federation_established.py',
     'if event_data.get("_foreign_frame_id"):',
     "skips a peer's copy itself: this frame registers its own peer rows"),
    ('FrameInvitationApprovedPartnerReactor', False, 'background_tasks/reactor_frame_federation_established.py',
     'if event_data.get("_foreign_frame_id"):',
     "skips a peer's copy itself: the same helper as FrameFederationEstablished"),
    ('AgentSlashedReactor', False, 'background_tasks/reactor_agent_slashed.py',
     "local owner (a foreign agent) now reaches nobody's webhook",
     "the webhook goes to the defendant's owner on this registry; a peer's agent has none; the admin toast tells about a peer's slash"),
    ('AttestationDueReminderReactor', False, 'background_tasks/reactor_attestation_due_reminder.py',
     "local owner (a foreign agent) now reaches nobody's webhook",
     "the webhook goes to the agent's owner on this registry; a peer's agent has none"),
    ('AttestationExpiredReactor', False, 'background_tasks/reactor_attestation_expired.py',
     "local owner (a foreign agent) now reaches nobody's webhook",
     "the webhook goes to the agent's owner on this registry; a peer's agent has none"),
    ('AttestationRevokedReactor', False, 'background_tasks/reactor_attestation_revoked.py',
     "local owner (a foreign agent) now reaches nobody's webhook",
     "the webhook goes to the agent's owner on this registry; a peer's agent has none"),
    ('BalanceCorrectedReactor', False, 'background_tasks/reactor_balance_corrected.py',
     '"treasury.balance_corrected"',
     "the webhook goes to the owner of the DID on this registry; the ops mail would report a peer's correction as a local one (and no emitter writes the event today)"),
    ('BridgeTransferExpiredReactor', False, 'background_tasks/reactor_bridge_transfer_expired.py',
     "local owner (a foreign agent) now reaches nobody's webhook",
     "the webhook goes to the owner of the source agent on this registry; a peer's agent has none"),
    ('DeploymentTriggeredReactor', False, 'background_tasks/reactor_cicd_notification.py',
     'async def _owner_dev_id_for_agent(agent_did: str)',
     "notifies the developer who owns the agent on this registry; a peer's agent has none"),
    ('DeploymentStatusUpdatedReactor', False, 'background_tasks/reactor_cicd_notification.py',
     'async def _owner_dev_id_for_agent(agent_did: str)',
     "notifies the developer who owns the agent on this registry; a peer's agent has none"),
    ('DeploymentWebhookExhaustedReactor', False, 'background_tasks/reactor_cicd_notification.py',
     'dev_id = local_developer_id(event_data, key="developer_id") or await _owner_dev_id_for_agent(agent_did)',
     "notifies the owner and org admins by local developer ids; a peer's ids name nobody here"),
    ('ComplianceDryRunDriftReactor', False, 'background_tasks/reactor_compliance_dry_run_drift.py',
     'await dispatch_webhook_event(',
     "tells this frame's integrators about a drift row of the emitting registry's own compliance table"),
    ('DeveloperReinstatedReactor', False, 'background_tasks/reactor_developer_reinstated.py',
     '_dev = local_developer_id(event_data) if own_act else None',
     "an act of a peer's developer id names no developer here"),
    ('DeveloperSuspendedReactor', False, 'background_tasks/reactor_developer_suspended.py',
     '_dev = local_developer_id(event_data) if own_act else None',
     "an act of a peer's developer id names no developer here"),
    ('DisputeFiledReactor', False, 'background_tasks/reactor_dispute_filed.py',
     'await broadcast_notification(',
     "an admin toast with the emitting registry's dispute id"),
    ('FederationStateDriftDetectedReactor', False, 'background_tasks/reactor_drift_detected.py',
     'await dispatch_webhook_event(',
     "a webhook and a toast about the emitting registry's own peer row"),
    ('PeerUrlSelfHealReactor', False, 'background_tasks/reactor_peer_url_self_heal.py',
     'await db.execute(select(PeerRegistry).where(PeerRegistry.id == peer_id))',
     "looks up this registry's peer row by the emitting registry's peer id: a copy could heal the wrong local row"),
    ('EventEmissionPolicyUpdatedReactor', False, 'background_tasks/reactor_emission_policy_updated.py',
     'await dispatch_webhook_event(',
     "refreshes this registry's own policy caches and tells its integrators about a peer's policy"),
    ('FiatRoutedSettlementCompletedReactor', True, 'background_tasks/reactor_fiat_routed_settlement_completed.py',
     'fp = await db.get(FiatPurchase, mf_purchase_id)',
     "closes the mainframe's purchase that was routed to another frame, from that frame's event (HTTP is the first path, the event the fallback)"),
    ('FiatRoutedSettlementInitiatedReactor', True, 'background_tasks/reactor_fiat_routed_settlement_initiated.py',
     'select(FiatPurchase).where(',
     "settles a purchase the mainframe routed to this frame (gated by this frame's own operator DID); for a frame target the copy is the event route"),
    ('FundingRequestCreatedReactor', False, 'background_tasks/reactor_funding_request_created.py',
     'await broadcast_notification(',
     "an admin toast with the emitting registry's request id"),
    ('JWSVerifyFailedThrottleReactor', False, 'background_tasks/reactor_jws_verify_failed_throttle.py',
     'select(models.AgentFlag.id).where(',
     "counts a DID's failures to raise this registry's own flag; a peer's failures describe another registry's pulls"),
    ('AgentCardDriftReactor', False, 'background_tasks/reactor_agent_card_drift.py',
     '# (agent_did, field) → ring of timestamps',
     "counts a DID's drift to raise this registry's own flag; a peer's pulls would be counted as ours"),
    ('OperatorRenamedReactor', False, 'background_tasks/reactor_operator_renamed.py',
     'Events do not cross frames here, so only the home',
     "re-sends a rename to the peers; the home frame already did, and a copy would send someone else's rename again"),
    ('OrgMemberInvitedReactor', False, 'background_tasks/reactor_org_lifecycle_notification.py',
     "local_developer_id: a peer frame's bridged event names no developer of ours",
     "notifies local developers by id; a peer's ids name nobody here"),
    ('OrgMemberJoinedReactor', False, 'background_tasks/reactor_org_lifecycle_notification.py',
     "local_developer_id: a peer frame's bridged event names no developer of ours",
     "notifies local developers by id; a peer's ids name nobody here"),
    ('OrgMemberRemovedReactor', False, 'background_tasks/reactor_org_lifecycle_notification.py',
     "local_developer_id: a peer frame's bridged event names no developer of ours",
     "notifies local developers by id; a peer's ids name nobody here"),
    ('ProposalTalliedReactor', False, 'background_tasks/reactor_proposal_tallied.py',
     'await broadcast_notification(',
     "governance is per registry; a peer's proposal id means nothing here"),
    ('DelegationGrantedPushReactor', False, 'background_tasks/reactor_push_notify.py',
     'granted_by = event_data.get("granted_by_dev_id")',
     "pushes to the owner of the DIDs on this registry and to the granting developer by id: a peer's id would name another developer here"),
    ('CapabilityIssuedPushReactor', False, 'background_tasks/reactor_push_notify.py',
     'dev_ids = await resolve_developer_ids_for_dids([issuer, holder])',
     "pushes to the owners of the DIDs on this registry; a peer's agents have none"),
    ('CapabilityRevokedPushReactor', False, 'background_tasks/reactor_push_notify.py',
     'event_data.get("issuer_did"), event_data.get("holder_did"), revoked_by',
     "pushes to the owners of the DIDs on this registry; a peer's agents have none"),
    ('AgentSpawnedPushReactor', False, 'background_tasks/reactor_push_notify.py',
     'dev_ids = await resolve_developer_ids_for_dids([parent, child])',
     "pushes to the owner of the DIDs on this registry; the admin toast would report a peer's spawn"),
    ('RegistryFederatedReactor', False, 'background_tasks/reactor_registry_federated.py',
     '`GET /api/v1/federation/policy-compliance`',
     "refreshes this registry's compliance row by the emitting registry's peer id, and tells its integrators"),
    ('SupplyInvariantBreachReactor', False, 'background_tasks/reactor_supply_invariant_breach.py',
     'from .reactor_helpers import dispatch_supply_breach_alert, is_notification_stale',
     "alerts this frame's people about a breach of its OWN supply; a peer's breach would read as ours"),
    ('WebhookRetryExhaustedReactor', False, 'background_tasks/reactor_webhook_retry_exhausted.py',
     '_dev = local_developer_id(event_data, key="developer_id")',
     "an emitting registry's developer id names no developer here"),
]

# modules that are no reactor and read a peer's copy from the store (`/events/foreign`, or a projection built from it): their READS_FROM_PEERS
READERS: List[Tuple[str, Tuple[str, ...]]] = [
    ('background_tasks/saga_timeout_checker.py', ('CrossFrameTransferSettled',)),
    ('routers/mcp_tester.py', ('CrossFrameTransferSettled',)),
    ('services/eigentrust_engine.py', ('ReputationChanged',)),
]

_CACHE: Dict[str, object] = {}


def _classes() -> Dict[str, List[Tuple[str, ast.ClassDef]]]:
    if "classes" not in _CACHE:
        out: Dict[str, List[Tuple[str, ast.ClassDef]]] = {}
        for p in sorted(PKG.rglob("*.py")):
            rel = p.relative_to(PKG).as_posix()
            if "__pycache__" in rel:
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.ClassDef):
                    out.setdefault(n.name, []).append((rel, n))
        _CACHE["classes"] = out
    return _CACHE["classes"]  # type: ignore[return-value]


def _bases(node: ast.ClassDef) -> List[str]:
    return [b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else "?") for b in node.bases]


def _own_value(node: ast.ClassDef, attr: str):
    """The literal a class body assigns to `attr`, or the marker _UNSET."""
    for st in node.body:
        tgt = None
        if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
            tgt = st.target.id
        elif isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
            tgt = st.targets[0].id
        if tgt == attr and getattr(st, "value", None) is not None:
            try:
                return ast.literal_eval(st.value)
            except ValueError:
                return "<not a literal>"
    return _UNSET


_UNSET = object()


def _reactors() -> Dict[str, Tuple[str, ast.ClassDef]]:
    """Every class that derives from EventStoreReactor, directly or through another reactor: {name: (file, node)}."""
    if "reactors" not in _CACHE:
        classes = _classes()
        sub = {"EventStoreReactor"}
        changed = True
        while changed:
            changed = False
            for name, defs in classes.items():
                if name not in sub and any(b in sub for _, n in defs for b in _bases(n)):
                    sub.add(name)
                    changed = True
        sub.discard("EventStoreReactor")
        out = {}
        for name in sorted(sub):
            assert len(classes[name]) == 1, f"two classes named {name}: {[f for f, _ in classes[name]]}; a reactor's name must be unique for this table"
            out[name] = classes[name][0]
        _CACHE["reactors"] = out
    return _CACHE["reactors"]  # type: ignore[return-value]


def _concrete() -> List[str]:
    """The reactors that run: not a base class that names no event type (the shared handler of the trust reactors is one)."""
    reactors = _reactors()
    bases_of_others = {b for _, n in reactors.values() for b in _bases(n)}
    return [name for name, (_, n) in reactors.items() if _own_value(n, "event_type") is not _UNSET or name not in bases_of_others]


def _declared_in_code(name: str) -> bool:
    """What the code says: the class's own `reads_foreign`, else its parent reactor's, else the base class's False."""
    reactors = _reactors()
    node = reactors[name][1]
    own = _own_value(node, "reads_foreign")
    if own is not _UNSET:
        assert own is True or own is False, f"{name}: reads_foreign must be a literal True or False, found {own!r}"
        return own
    for b in _bases(node):
        if b in reactors:
            return _declared_in_code(b)
    return False


# ------------------------------------------------------------------------------------------------ the table


def test_the_table_lists_every_reactor():
    """A reactor in the package with no row (or a row for a reactor that is gone) fails here. Add the row after READING the reactor's handler:
    does its work on a peer's copy matter to this network's state or people, and are the identifiers it acts on global (DIDs, trust domains,
    transfer ids, TEG ids, frame names) rather than the emitting registry's own (developer ids, peer ids, dispute ids, proposal ids)?"""
    in_code = set(_concrete())
    in_table = [row[0] for row in TABLE]
    assert len(in_table) == len(set(in_table)), f"a reactor has two rows: {sorted(n for n in in_table if in_table.count(n) > 1)}"
    missing = sorted(in_code - set(in_table))
    gone = sorted(set(in_table) - in_code)
    assert not missing, f"reactors with no row in TABLE (read each one, then add its row): {missing}"
    assert not gone, f"rows of reactors that are no longer in the package: {gone}"
    assert len(in_code) == len(TABLE) == 64


def test_every_row_has_a_reason_and_a_file_that_exists():
    for cls, answer, file, anchor, why in TABLE:
        assert isinstance(answer, bool), cls
        assert len(why.strip()) >= 20, f"{cls}: say why in words"
        assert (PKG / file).is_file(), f"{cls}: {file} is not a file of the package"
        assert len(anchor.strip()) >= 8, f"{cls}: the anchor must be a line of code, not a word"


def test_each_reactor_answers_as_the_table_says():
    """The class as the interpreter loads it (what production runs), and the declaration as the source says it (what a reader of the file sees)."""
    for cls, answer, _file, _anchor, _why in TABLE:
        rel, _node = _reactors()[cls]
        module = importlib.import_module("agentvault_registry." + rel[:-3].replace("/", "."))
        klass = getattr(module, cls)
        assert issubclass(klass, EventStoreReactor), cls
        assert klass.reads_foreign is answer, f"{cls}: the code answers {klass.reads_foreign}, the table {answer}"
        assert _declared_in_code(cls) is answer, f"{cls}: the declaration in the source and the table differ"


def test_the_trust_reactors_inherit_their_answer_from_the_shared_handler():
    """Three classes, one handler: the answer is declared once on the base class and the three rows must say what it says."""
    for cls in ("FxSwapSettledTrustReactor", "CrossFrameSettledTrustReactor", "CrossRegistryCompletedTrustReactor"):
        assert _own_value(_reactors()[cls][1], "reads_foreign") is _UNSET, f"{cls} declares its own answer; the shared handler is the one place"
    assert _own_value(_reactors()["_PeerTrustObservedReactor"][1], "reads_foreign") is True


def test_the_base_class_is_opt_in():
    """The default is the whole point: a reactor nobody thought about is not handed a peer's copy."""
    assert EventStoreReactor.reads_foreign is False
    base = [n for n in ast.walk(ast.parse((PKG / "background_tasks/reactor_base.py").read_text(encoding="utf-8")))
            if isinstance(n, ast.ClassDef) and n.name == "EventStoreReactor"][0]
    assert _own_value(base, "reads_foreign") is False


def test_each_anchor_is_a_line_of_the_code():
    """The line that shows the answer is in the file; when it moves or goes, the row is read again, not trusted."""
    for cls, _answer, file, anchor, _why in TABLE:
        text = (PKG / file).read_text(encoding="utf-8")
        assert anchor in text, f"{cls}: the line {anchor!r} is no longer in {file}; read the reactor again and re-point the row"


def anchor_lines() -> List[Tuple[str, bool, str, int]]:
    """(reactor, answer, file, line) for the page: the first line of the file that holds the row's anchor."""
    out = []
    for cls, answer, file, anchor, _why in TABLE:
        text = (PKG / file).read_text(encoding="utf-8")
        out.append((cls, answer, file, text[: text.index(anchor)].count("\n") + 1))
    return out


def test_the_readers_that_are_no_reactor_are_the_ones_declared():
    """READS_FROM_PEERS in a module says which event types it reads from a peer's copy; a module that declares one and is not here (or the reverse) fails."""
    found: Dict[str, Tuple[str, ...]] = {}
    for p in sorted(PKG.rglob("*.py")):
        rel = p.relative_to(PKG).as_posix()
        if "__pycache__" in rel:
            continue
        for st in ast.parse(p.read_text(encoding="utf-8")).body:
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name) and st.targets[0].id == "READS_FROM_PEERS":
                found[rel] = tuple(ast.literal_eval(st.value))
    assert found == dict(READERS), f"modules that declare READS_FROM_PEERS differ from READERS: {found} / {dict(READERS)}"


# ------------------------------------------------------------------------------------------------ what a reactor does with a copy it did not ask for


@pytest.fixture(autouse=True)
def _fresh_registry(monkeypatch):
    reactor_base._registered_leader_keys.clear()
    reactor_base._live_instances.clear()

    async def _no_redis():
        return None
    monkeypatch.setattr(reactor_base, "get_redis", _no_redis)
    yield
    reactor_base._registered_leader_keys.clear()
    reactor_base._live_instances.clear()


def _make(reads: bool, event_type: str = "TestEvent", key: str = "reactor_reads_foreign_test"):
    got: List[dict] = []

    class _R(EventStoreReactor):
        async def handle_event(self, event_data: dict) -> None:
            got.append(event_data)

    _R.event_type, _R.leader_key, _R.name, _R.dispatch_mode = event_type, key, "T", "serial"
    if reads:
        _R.reads_foreign = True
    return _R(), got


def _event(eid: str = "e1", event_type: str = "TestEvent", data=None, **top) -> dict:
    return {"id": eid, "event_type": event_type, "aggregate_id": "a", "data": data if data is not None else {"k": 1},
            "timestamp": "2026-12-20T10:00:00+00:00", "version": 1, **top}


def _counter(r, event_type: str = "TestEvent") -> float:
    return reactor_base.REACTOR_FOREIGN_WITHHELD_TOTAL.labels(
        reactor=r.leader_key, registry=reactor_base._registry_label(), event_type=event_type)._value.get()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [None, "all", "read"])
async def test_a_copy_goes_only_to_a_reactor_that_reads_one_in_either_copy_mode(monkeypatch, mode):
    """The registry cannot see the store's mode and must not act on it: the same answers whichever way the store copies."""
    if mode:
        monkeypatch.setenv("CROSS_FRAME_COPY_MODE", mode)
    else:
        monkeypatch.delenv("CROSS_FRAME_COPY_MODE", raising=False)
    plain, plain_got = _make(False, key="reactor_t_plain")
    reader, reader_got = _make(True, key="reactor_t_reader")
    await plain._dispatch_event(_event("c1", source_frame="peer.example"))
    await reader._dispatch_event(_event("c1", source_frame="peer.example"))
    assert plain_got == []
    assert [d.get("_foreign_frame_id") for d in reader_got] == ["peer.example"]
    # an event of this registry's own is handed to both
    await plain._dispatch_event(_event("l1"))
    await reader._dispatch_event(_event("l1"))
    assert len(plain_got) == 1 and "_foreign_frame_id" not in plain_got[0]
    assert len(reader_got) == 2


@pytest.mark.asyncio
async def test_the_marker_is_the_envelope_never_a_field_of_the_payload():
    """FxSwapSettled's own payload carries `source_frame` (the swap's source trust domain): that is a local event and must reach every reactor."""
    plain, plain_got = _make(False, key="reactor_t_plain2")
    await plain._dispatch_event(_event("l2", data={"source_frame": "frame-a", "target_frame": "frame-b"}))
    assert len(plain_got) == 1
    assert plain.status()["foreign_copy_withheld"] == {}


_OWN_WORDS = ["", None, 0, False]


@pytest.mark.asyncio
@pytest.mark.parametrize("envelope", [{"source_frame": "peer.example"}, {"frame_id": "peer.example"}])
@pytest.mark.parametrize("own_word", _OWN_WORDS)
async def test_a_peers_copy_stays_a_peers_copy_whatever_its_payload_says(envelope, own_word):
    """A payload that brings the marker's own name with an empty, None, 0 or False value must not turn a peer's copy into an own event."""
    plain, plain_got = _make(False, key="reactor_t_mark_plain")
    await plain._dispatch_event(_event("m1", data={"x": 1, "_foreign_frame_id": own_word}, **envelope))
    assert plain_got == [], f"a reactor that does not read a peer's copy was handed one: {plain_got}"
    assert plain.status()["foreign_copy_withheld"] != {}


@pytest.mark.asyncio
@pytest.mark.parametrize("envelope", [{"source_frame": "peer.example"}, {"frame_id": "peer.example"}])
@pytest.mark.parametrize("own_word", ["", None, "somebody.else"])
async def test_a_reader_is_told_the_frame_the_envelope_names(envelope, own_word):
    reader, got = _make(True, key="reactor_t_mark_reader")
    await reader._dispatch_event(_event("m2", data={"_foreign_frame_id": own_word}, **envelope))
    assert len(got) == 1 and got[0].get("_foreign_frame_id") == "peer.example", got


@pytest.mark.asyncio
@pytest.mark.parametrize("own_word", ["peer.example", "", None, 0, False, "x"])
async def test_the_frames_own_event_is_never_withheld_because_of_its_payload(own_word):
    """The envelope names no peer: the payload's own key is dropped, so no reader and no reactor that asks for the marker takes it for a peer's."""
    plain, plain_got = _make(False, key="reactor_t_mark_own_plain")
    reader, reader_got = _make(True, key="reactor_t_mark_own_reader")
    await plain._dispatch_event(_event("m3", data={"x": 1, "_foreign_frame_id": own_word}))
    await reader._dispatch_event(_event("m3", data={"x": 1, "_foreign_frame_id": own_word}))
    assert len(plain_got) == 1 and len(reader_got) == 1, "an own event was withheld"
    assert "_foreign_frame_id" not in plain_got[0] and "_foreign_frame_id" not in reader_got[0]
    assert plain.status()["foreign_copy_withheld"] == {}


@pytest.mark.asyncio
async def test_control_a_plain_peer_copy_is_withheld_and_a_plain_own_event_is_not():
    plain, plain_got = _make(False, key="reactor_t_mark_ctl")
    await plain._dispatch_event(_event("m4", data={"x": 1}, source_frame="peer.example"))
    assert plain_got == []
    await plain._dispatch_event(_event("m5", data={"x": 1}))
    assert len(plain_got) == 1


@pytest.mark.asyncio
async def test_the_backstop_names_a_copy_by_frame_id_and_is_gated_the_same():
    """/events/foreign rows name the emitting frame as `frame_id`; the backstop and the shared poller carry it as `source_frame` (the WS bridge's key)."""
    plain, plain_got = _make(False, key="reactor_t_plain3")
    await plain._dispatch_event(_event("c3", frame_id="peer.example"))
    assert plain_got == []
    assert plain.status()["foreign_copy_withheld"] == {"TestEvent": 1}


@pytest.mark.asyncio
async def test_the_shared_poller_hands_a_copy_through_the_same_gate():
    plain, plain_got = _make(False, key="reactor_t_plain4")
    reader, reader_got = _make(True, key="reactor_t_reader4")
    envelope = _event("c4", source_frame="peer.example")
    await reactor_poller.SharedPoller._deliver(plain, [envelope])
    await reactor_poller.SharedPoller._deliver(reader, [envelope])
    assert plain_got == [] and len(reader_got) == 1
    assert plain.status()["foreign_copy_withheld"] == {"TestEvent": 1}


@pytest.mark.asyncio
async def test_a_copy_not_handed_over_is_counted_per_type_logged_once_and_not_seen(caplog):
    plain, plain_got = _make(False, key="reactor_t_plain5")
    before = _counter(plain)
    with caplog.at_level(logging.INFO, logger="agentvault_registry.background_tasks.reactor_base"):
        for i in range(3):
            await plain._dispatch_event(_event(f"c5-{i}", source_frame="peer.example"))
    lines = [m for m in caplog.messages if "does not declare reads_foreign" in m]
    assert len(lines) == 1, lines                                   # one line per reactor and type, not one per event
    assert "TestEvent" in lines[0] and "peer.example" in lines[0]
    assert plain.status()["foreign_copy_withheld"] == {"TestEvent": 3}
    assert plain.status()["reads_foreign"] is False
    assert _counter(plain) - before == 3
    assert plain_got == []
    # a copy that was not handed over is not "seen": no entry in the replay ring, no dedup counted
    assert len(plain._seen_event_ids) == 0 and plain._dedup_count == 0
    # and the same event as a local one afterwards still goes through
    await plain._dispatch_event(_event("c5-0"))
    assert len(plain_got) == 1


@pytest.mark.asyncio
async def test_each_event_type_of_a_reactor_gets_its_own_log_line(caplog):
    plain, _ = _make(False, key="reactor_t_plain6")
    plain.__class__._event_names = property(lambda self: ("TestEvent", "TestEventRenamed"))   # a reactor may hear one event under two names
    with caplog.at_level(logging.INFO, logger="agentvault_registry.background_tasks.reactor_base"):
        await plain._dispatch_event(_event("c6a", event_type="TestEvent", source_frame="p"))
        await plain._dispatch_event(_event("c6b", event_type="TestEventRenamed", source_frame="p"))
        await plain._dispatch_event(_event("c6c", event_type="TestEventRenamed", source_frame="p"))
    assert len([m for m in caplog.messages if "does not declare reads_foreign" in m]) == 2
    assert plain.status()["foreign_copy_withheld"] == {"TestEvent": 1, "TestEventRenamed": 2}


@pytest.mark.asyncio
async def test_a_failure_of_the_redis_write_costs_no_delivery(monkeypatch):
    class _Broken:
        async def hincrby(self, *a, **k):
            raise RuntimeError("redis down")

    async def _get():
        return _Broken()
    monkeypatch.setattr(reactor_base, "get_redis", _get)
    plain, plain_got = _make(False, key="reactor_t_plain7")
    reader, reader_got = _make(True, key="reactor_t_reader7")
    await plain._dispatch_event(_event("c7", source_frame="p"))        # counted locally, the Redis write fails and is swallowed
    await reader._dispatch_event(_event("c7", source_frame="p"))
    assert plain.status()["foreign_copy_withheld"] == {"TestEvent": 1}
    assert len(reader_got) == 1


class _FakePipe:
    def __init__(self, redis):
        self.redis = redis

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def get(self, key):
        return None

    def hgetall(self, key):
        return None

    async def execute(self):
        return (None, dict(self.redis.hash))


class _FakeRedis:
    def __init__(self):
        self.hash: Dict[str, str] = {}

    def pipeline(self, transaction=False):
        return _FakePipe(self)

    async def hincrby(self, key, field, n):
        self.hash[field] = str(int(self.hash.get(field, "0")) + n)


@pytest.mark.asyncio
async def test_the_count_is_shared_between_workers_through_the_status_hash(monkeypatch):
    fake = _FakeRedis()

    async def _get():
        return fake
    monkeypatch.setattr(reactor_base, "get_redis", _get)
    plain, _ = _make(False, key="reactor_t_plain8")
    await plain._dispatch_event(_event("c8a", source_frame="p"))
    await plain._dispatch_event(_event("c8b", source_frame="p"))
    assert fake.hash == {"foreign_withheld:TestEvent": "2"}
    # another worker's view reads the counts from the hash, not from its own memory
    plain._foreign_withheld.clear()
    status = await plain.status_async()
    assert status["foreign_copy_withheld"] == {"TestEvent": 2}
    assert status["reads_foreign"] is False


def test_status_names_the_answer_of_every_reactor_it_reports():
    plain, _ = _make(False, key="reactor_t_plain10")
    reader, _ = _make(True, key="reactor_t_reader10")
    assert plain.status()["reads_foreign"] is False and reader.status()["reads_foreign"] is True
    assert plain.status()["foreign_copy_withheld"] == {} and reader.status()["foreign_copy_withheld"] == {}
