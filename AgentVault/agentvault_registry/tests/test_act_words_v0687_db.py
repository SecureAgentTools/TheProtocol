"""V0687 87-EV: what is typed in an administrative act is kept in the audit log, and no event carries it.

One table of doors (DOORS), each gone through as a caller goes through it: the real route, a REAL Postgres, and the typed text
with an address inside. For every door:

  - the event was sent, names its row of the audit log by `audit_id`, and that row already stood when the event went out (read
    on a connection of its own at that moment), with the text under its name and the actor's id;
  - no event the act sent carries the text, and the act's own event carries no address;
  - an administrator's page finds the text and the actor beside the event, and a public page still finds neither;
  - where the act's record has a place for the text, it is there too;
  - when the commit fails, neither the row nor the event exists.

After the table: the acts of the ledger (the units have moved before the registry writes), what a caller without an account sends (a
frame that asks to federate, a payment message that is refused), the person's own webhook and the ones that go to every subscriber,
a person's own activity, the administrators' pages that read the store, and the audit log's read of one row; last the federation
suite's own row about an account's events, driven against these routes.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import inspect
import json
import os
import pathlib
import random
import runpy
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.event_emitter import EventEmitter  # noqa: E402
from agentvault_registry.identifiers import WORDS_WITHHELD, withhold_personal_ids  # noqa: E402
from agentvault_registry.services import act_words  # noqa: E402
from tests import _audit_log_table  # noqa: E402

Caller = httpx.AsyncClient          # the test's own client: the ledger's doors below replace the name in httpx
EMIT = inspect.signature(EventEmitter.emit)
NOW = dt.datetime.now(dt.timezone.utc)


class Stopped(Exception):
    """The act's own commit failed (World.failing): the rest of a door is not asked."""


class World:
    def __init__(self, maker):
        self.maker, self.failing = maker, False
        self.typed = f"Words typed at the door {uuid.uuid4().hex[:8]}, ask iris@example.org"
        self.sent, self.hooks, self.caller, self.agent_caller = [], [], None, None

    # ---- the callers and what they own
    async def add(self, row):
        async with self.maker() as s:
            s.add(row)
            await s.commit()
            await s.refresh(row)
        return row

    async def account(self, name="person", **cols):
        name = f"{name}-{uuid.uuid4().hex[:8]}"
        return await self.add(models.Developer(name=name, email=f"{name}@example.org", hashed_password="x", is_verified=True, **cols))

    async def agent(self, owner=None, *, card=False, **cols):
        owner = owner or await self.account()
        did = f"did:theprotocol:here.example:{uuid.uuid4()}"
        got = await self.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                                          creator_developer_id=owner.id, **{"status": "active", **cols}))
        if card:
            await self.add(models.AgentCard(developer_id=owner.id, agent_did=did, name="an agent", card_data={"name": "an agent"}))
        return got

    async def peer(self, **cols):
        name = f"Peer {uuid.uuid4().hex[:8]}"
        td = f"{uuid.uuid4().hex[:8]}.peer.example"
        return await self.add(models.PeerRegistry(**{
            "name": name, "base_url": f"https://{td}", "trust_domain": td, "status": "ACTIVE", "owner_developer_id": self.caller.id,
            "admin_contact_email": f"ops@{td}", "discovery_auth_info": {"operator_did": f"did:theprotocol:{td}:op"}, **cols}))

    async def compliance(self, peer, **cols):
        return await self.add(models.FederatedRegistryCompliance(**{
            "peer_registry_id": peer.id, "policy_json": {"a": 1}, "policy_hash": "1" * 64, "policy_version": 1,
            "federation_status": "federated", **cols}))

    async def licence(self, **cols):
        key = f"key-{uuid.uuid4().hex}"
        row = await self.add(models.FederationLicense(**{
            "operator_name": "an operator", "operator_did": f"did:theprotocol:op:{uuid.uuid4().hex[:8]}", "status": "active",
            "license_key_hash": hashlib.sha256(key.encode()).hexdigest(), "license_key_prefix": key[:12], **cols}))
        return row, key

    async def operator(self, **cols):
        return await self.add(models.OperatorApplication(**{
            "name": f"operator {uuid.uuid4().hex[:8]}", "email": "op@example.org", "status": "approved", "activated_at": NOW, **cols}))

    async def read_owner(self, did):
        async with self.maker() as s:
            return (await s.execute(select(models.Developer).join(models.Agent, models.Agent.creator_developer_id == models.Developer.id)
                                    .where(models.Agent.did == did))).scalar_one()

    async def read(self, model, key, column):
        async with self.maker() as s:
            return (await s.execute(select(getattr(model, column)).where(model.id == key))).scalar_one()

    # ---- the doors
    async def call(self, method, path, body=None, *, headers=None, agent=None):
        self.agent_caller = agent
        async with Caller(transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False), base_url="https://here.example") as c:
            r = await c.request(method, path, json=body, headers=headers)
        if self.failing:
            raise Stopped(r.status_code)
        assert r.status_code < 300, (method, path, r.status_code, r.text)
        return r.json()

    async def emitted(self, kind, *, within=5.0):
        """The last event of this kind, waiting for the ones a door sends from a task."""
        until = asyncio.get_running_loop().time() + within
        while True:
            got = [e for e in self.sent if e["event_type"] == kind]
            if got or asyncio.get_running_loop().time() > until:
                assert got, f"no {kind} was sent; sent: {[e['event_type'] for e in self.sent]}"
                return got[-1]
            await asyncio.sleep(0.02)

    async def rows_with(self, words):
        async with self.maker() as s:
            return (await s.execute(text("SELECT id, action, details FROM security_audit_logs WHERE details LIKE :w"),
                                    {"w": f"%{words}%"})).all()


async def _nothing(*a, **kw):
    return None


async def _ok(*a, **kw):
    return SimpleNamespace(ok=True, message="ok")


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        if not (await conn.execute(text("SELECT to_regclass('public.act_words_v0687')"))).scalar():
            await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
            await conn.run_sync(models.Base.metadata.create_all)
            await _audit_log_table.make(conn)
            await conn.execute(text("CREATE TABLE act_words_v0687 (built int)"))
    world = World(async_sessionmaker(engine, expire_on_commit=False))
    world.caller = await world.account("admin", is_admin=True)

    from fastapi import FastAPI

    from agentvault_registry import database, security
    from agentvault_registry.background_tasks import push_notify, reactor_helpers
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import (admin_agents, admin_broadcast, admin_developers, admin_federation, admin_health,
                                             admin_jurisdiction, agent_card_drift_admin, agent_flags_admin, attestations,
                                             cloud_operators, consul_admin, enforcement_admin, federation_admission,
                                             federation_cli_audit, federation_licenses, fiat_onramp, frame_invitations,
                                             funding_requests, operator_applications, reputation_signal, teg_integration, utils)
    from agentvault_registry.services import coordinated_suspension as cs

    async def emit(self, *args, **kwargs):
        """The emitter's own emit: the event as it would be stored, and the row it names as it stands at this moment."""
        call = EMIT.bind(self, *args, **kwargs)
        call.apply_defaults()
        event = {k: v for k, v in call.arguments.items() if k != "self"}
        async with world.maker() as own:
            named = (event["data"] or {}).get("audit_id")
            event["row"] = (await act_words.rows(own, [named])).get(named) if named else None
        event["said"] = json.dumps({k: event[k] for k in ("event_type", "aggregate_id", "aggregate_type", "data", "metadata",
                                                          "idempotency_key")}, default=str)
        world.sent.append(event)
        return True

    async def hook(event, payload, *a, **kw):
        world.hooks.append((event, payload, kw.get("developer_id")))

    monkeypatch.setattr(EventEmitter, "emit", emit)
    monkeypatch.setattr(database, "AsyncSessionLocal", world.maker)
    monkeypatch.setattr(shared_limiter, "enabled", False)
    for name in ("notify", "notify_agent_owners", "notify_audience"):
        monkeypatch.setattr(push_notify, name, _nothing)
    for name in ("dispatch_webhook_event", "dispatch_webhook_for_agents"):
        monkeypatch.setattr(reactor_helpers, name, hook)
    monkeypatch.setattr(security, "api_key_grants_admin", lambda: True)
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)

    async def lever(*a, **kw):
        return True
    for name in ("_teg_suspend", "_teg_reinstate", "_cross_teg_set_block"):
        monkeypatch.setattr(cs, name, lever)
    for module in (operator_applications, frame_invitations):
        for name in ("_send_themed_notification", "_send_themed_email_fnf"):
            monkeypatch.setattr(module, name, lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(operator_applications, "_sync_operator_licence_status", _nothing)
    monkeypatch.setattr("agentvault_registry.services.operator_revoker.revoke_operator", lambda *a: SimpleNamespace(
        spire_agent_banned=True, spire_entries_deleted=1, spire_agent_evicted=True, docker_creds_removed=True, errors=[]))
    monkeypatch.setattr(federation_licenses, "_sync_license_to_eventstore", _nothing)
    monkeypatch.setattr(funding_requests, "_send_funding_rejection_email", _nothing)
    monkeypatch.setattr(frame_invitations, "get_frame_trust_manager", lambda: None)
    monkeypatch.setattr(attestations, "ZKP_PHASE_2_ENABLED", True)
    monkeypatch.setattr(attestations, "ZKP_PHASE_3_ENABLED", False)
    monkeypatch.setenv("OPERATOR_CLI_AUDIT_EMIT_ENABLED", "true")
    monkeypatch.setattr("agentvault_registry.core.mainframe_gate.is_mainframe", lambda: True)

    app = world.app = FastAPI()
    register_error_handlers(app)
    app.state.limiter = shared_limiter
    for module, prefix in ((admin_broadcast, "/api/v1"), (admin_federation, "/api/v1"), (admin_health, "/api/v1"),
                           (agent_card_drift_admin, "/api/v1"), (agent_flags_admin, "/api/v1"), (reputation_signal, "/api/v1"),
                           (teg_integration, "/api/v1"), (admin_agents, ""), (admin_developers, ""), (admin_jurisdiction, ""),
                           (attestations, ""), (cloud_operators, ""), (consul_admin, ""), (enforcement_admin, ""),
                           (federation_admission, ""), (federation_cli_audit, ""), (federation_licenses, ""),
                           (frame_invitations, ""), (operator_applications, "")):
        app.include_router(module.router, prefix=prefix)
    app.include_router(fiat_onramp.admin_router)
    app.include_router(funding_requests.agent_router)
    app.include_router(funding_requests.admin_router)

    async def session():
        async with world.maker() as s:
            if world.failing:
                async def away():
                    raise RuntimeError("the database is away")
                s.commit = away
            yield s
    app.dependency_overrides.update({database.get_db: session, security.get_current_developer: lambda: world.caller,
                                     utils.get_current_agent: lambda: world.agent_caller,
                                     teg_integration._observe_issuance_gate: lambda: None})
    world.monkeypatch = monkeypatch
    yield world
    await asyncio.sleep(0)
    await engine.dispose()


# ============================================================================================================ the doors
DOORS, MOVES = [], []


def door(*events, word="reason", by="admin", table=DOORS):
    """A door of the table: the events its act sends, the name its text is kept under, the kind of actor. The function goes through
    it with `w.typed` and answers the text its record keeps, or None where the audit log is the text's only place. MOVES are the
    acts the ledger has done before the registry writes a row: theirs is a transaction of its own."""
    def put(act):
        table.append(pytest.param(act, events, word, by, id=act.__name__))
        return act
    return put


@door("AgentOwnershipTransferred")
async def an_agent_gets_another_owner(w):
    a, to = await w.agent(card=True), await w.account()
    await w.call("POST", f"/api/v1/admin/agents/{a.did}/transfer-ownership", {"new_creator_developer_id": to.id, "reason": w.typed})


@door("AgentHardDeleted")
async def an_agent_is_deleted(w):
    a = await w.agent(card=True)
    await w.call("DELETE", f"/api/v1/admin/agents/{a.did}", {"reason": w.typed, "confirm_did": a.did})


@door("AgentSuspended")
async def an_agent_is_suspended(w):
    a = await w.agent()
    await w.call("POST", "/api/v1/admin/agents/bulk/suspend", {"agent_dids": [a.did], "reason": w.typed})


@door("AgentReinstated", word="prior_reason")
async def an_agent_is_reinstated(w):
    a = await w.agent(status="suspended", enforcement_status="suspended")
    await w.call("POST", "/api/v1/admin/agents/bulk/reinstate", {"agent_dids": [a.did], "reason": w.typed})


@door("AdminBulkRefreshCards")
async def cards_are_read_again(w):
    async def pulled(did):
        return {"status": "ok"}
    w.monkeypatch.setattr("agentvault_registry.background_tasks.agent_card_pullsync.trigger_pull_for_did", pulled)
    a = await w.agent(card=True)
    await w.call("POST", "/api/v1/admin/agents/bulk/refresh-cards", {"agent_dids": [a.did], "reason": w.typed})


@door("CommanderFlaggedDrift", word="note")
async def a_drift_is_flagged(w):
    a = await w.agent(card=True)
    await w.call("POST", f"/api/v1/admin/agent-card-drift/{a.did}/force-register", {"note": w.typed})


@door("AgentFlagAcknowledged", word="ack_notes")
async def an_agents_flag_is_acknowledged(w):
    a = await w.agent(card=True)
    flag = await w.add(models.AgentFlag(agent_did=a.did, flag_type="drift"))
    await w.call("POST", f"/api/v1/admin/agents/{a.did}/flags/{flag.id}/acknowledge", {"notes": w.typed})
    return await w.read(models.AgentFlag, flag.id, "ack_notes")


@door("DeveloperSuspended")
async def an_account_is_suspended(w):
    person = await w.account()
    await w.agent(person)
    await w.call("POST", f"/api/v1/admin/developers/{person.id}/suspend", {"reason": w.typed})
    return await w.read(models.Developer, person.id, "suspended_reason")


@door("DeveloperReinstated", word="prior_reason")
async def an_account_is_reinstated(w):
    person = await w.account(is_suspended=True, suspended_reason=w.typed)
    await w.call("POST", f"/api/v1/admin/developers/{person.id}/reinstate")


@door("DeveloperDisable2FA")
async def an_accounts_second_factor_is_switched_off(w):
    person = await w.account(two_fa_enabled=True)
    await w.call("POST", f"/api/v1/admin/developers/{person.id}/disable-2fa", {"reason": w.typed})


@door("ProvisioningGifted")
async def an_account_gets_provisioning(w):
    person = await w.account()
    await w.call("POST", f"/api/v1/admin/developers/{person.id}/gift-provisioning", {"months": 2, "reason": w.typed})


@door("DeveloperDeleted")
async def an_account_is_deleted(w):
    person = await w.account()
    await w.call("DELETE", f"/api/v1/admin/developers/{person.id}", {"reason": w.typed, "confirm_email": person.email})
    return await w.read(models.Developer, person.id, "suspended_reason")


@door("AdminBroadcastSent", word="title")
async def a_notice_goes_to_one_organization(w):
    from agentvault_registry.routers import admin_broadcast
    w.monkeypatch.setattr(admin_broadcast.ws_manager, "broadcast", _nothing)
    org = await w.add(models.Organization(id=f"org-{uuid.uuid4().hex[:8]}", name="a firm", slug=f"firm-{uuid.uuid4().hex[:8]}",
                                          owner_id=w.caller.id))
    sent = await w.call("POST", "/api/v1/admin/broadcasts", {"title": w.typed, "body": "the body", "target_org_id": org.id})
    return await w.read(models.AdminBroadcast, sent["id"], "title")


@door("PeerRegistryDeactivated")
async def a_peer_is_deactivated(w):
    p = await w.peer()
    await w.call("POST", f"/api/v1/admin/federation/peers/{p.id}/deactivate?reason={httpx.QueryParams({'r': w.typed})['r']}")


@door("EventEmissionPolicyUpdated", word="description")
async def an_emission_policy_is_described(w):
    from agentvault_registry import event_emitter
    w.monkeypatch.setattr(event_emitter, "_load_emission_policies", _nothing)
    w.monkeypatch.setattr(event_emitter, "publish_emission_policy_invalidation", _nothing)
    row = await w.add(models.EventEmissionPolicy(event_type=f"Kind{uuid.uuid4().hex[:8]}"))
    await w.call("PUT", f"/api/v1/admin/event-emission-policies/{row.event_type}", {"description": w.typed})
    return await w.read(models.EventEmissionPolicy, row.id, "description")


@door("RegulatoryAuthorizationRevoked")
async def a_permit_is_withdrawn(w):
    row = await w.add(models.RegulatoryAuthorization(action="transfer", authority="an authority", jurisdiction="EU",
                                                     reference_id=f"ref-{uuid.uuid4().hex[:8]}", valid_from=NOW,
                                                     recorded_by_dev_id=w.caller.id, status="active"))
    await w.call("POST", f"/api/v1/admin/jurisdiction-profile/authorizations/{row.id}/revoke", {"reason": w.typed})
    return await w.read(models.RegulatoryAuthorization, row.id, "revoke_reason")


async def _attestation(w, agent):
    return await w.add(models.Attestation(agent_did=agent.did, circuit_id="a_circuit", circuit_version="v1", public_inputs={},
                                          proof_hash="0" * 64, verified=True))


@door("AttestationRevoked", word="revoked_reason")
async def an_administrator_revokes_an_attestation(w):
    row = await _attestation(w, await w.agent())
    await w.call("POST", f"/api/v1/attestations/admin/{row.id}/revoke", {"reason": w.typed})
    return await w.read(models.Attestation, row.id, "revoked_reason")


@door("AttestationRevoked", word="revoked_reason", by="agent")
async def an_agent_revokes_its_attestation(w):
    a = await w.agent()
    row = await _attestation(w, a)
    await w.call("POST", f"/api/v1/attestations/{row.id}/revoke", {"reason": w.typed}, agent=a)
    return await w.read(models.Attestation, row.id, "revoked_reason")


@door("PeerRegistryDeactivated")
async def an_operator_is_torn_down(w):
    from agentvault_registry.routers import cloud_operators
    from agentvault_registry.services.cloud_provisioner import CloudTeardownResult
    p, op = await w.peer(), await w.operator(cloud_hosted=True)

    async def gone(*a, **kw):
        return CloudTeardownResult(containers_stopped=True, nginx_removed=True, peer_deactivated=True, stack_archived=True,
                                   peer_snapshot={"peer_id": p.id, "peer_name": p.name, "peer_url": p.base_url, "prior_status": "ACTIVE"})
    w.monkeypatch.setattr(cloud_operators, "teardown_cloud_operator", gone)
    await w.call("POST", f"/api/v1/admin/cloud-operators/{op.id}/teardown", {"reason": w.typed})


@door("ComplianceEnforcementModeChanged")
async def the_compliance_mode_is_changed(w):
    now = (await _state(w)).compliance_enforcement_mode
    mode = next(m for m in ("dry_run", "enforcing") if m != now)
    await w.call("POST", "/api/v1/admin/federation/compliance/enforcement-mode", {"mode": mode, "reason": w.typed})


async def _state(w):
    key = models.REGISTRY_STATE_SINGLETON_ID
    async with w.maker() as s:
        row = (await s.execute(select(models.RegistryOperatingState).where(models.RegistryOperatingState.id == key))).scalar_one_or_none()
    return row or await w.add(models.RegistryOperatingState(id=key, compliance_enforcement_mode="dry_run"))


@door("ComplianceEnforcementModeChanged")
async def one_checks_mode_is_changed(w):
    from agentvault_registry.services import compliance_checks as cc
    await _state(w)
    w.monkeypatch.setattr(cc, "CHECKS", [SimpleNamespace(name="a_check")])
    before = cc.modes_of(await _state(w)).get("a_check") if hasattr(cc, "modes_of") else None
    await w.call("POST", "/api/v1/admin/federation/compliance/enforcement-mode",
                 {"mode": "enforcing" if before == "dry_run" else "dry_run", "reason": w.typed, "check": "a_check"})


@door("ComplianceBaselineAccepted")
async def a_peers_baseline_is_accepted(w):
    from agentvault_registry.routers import consul_admin
    p = await w.peer()
    row = await w.compliance(p)

    async def read(peer):
        return {"policy_hash": "2" * 64, "policy_version": 2, "policy_source": "its own", "registry_did": "did:theprotocol:peer"}, None
    w.monkeypatch.setattr(consul_admin, "get_compliance_poller", lambda: SimpleNamespace(_fetch_policy_compliance=read))
    await w.call("POST", f"/api/v1/admin/federation/compliance/peers/{p.id}/accept-baseline",
                 {"expected_hash": "2" * 64, "reason": w.typed})
    return json.dumps(await w.read(models.FederatedRegistryCompliance, row.id, "policy_json"))


@door("SlashWaterfallChanged")
async def the_slash_order_is_changed(w):
    await w.call("PUT", "/api/v1/admin/enforcement/policy/section/slash_waterfall",
                 {"value": [{"source": "liquid", "max_percent": random.randint(1, 99_999) / 1000}], "reason": w.typed})


@door("FederationPolicyUpdated", word="change_summary")
async def a_peers_policy_is_updated(w):
    from agentvault_registry.routers import federation_admission
    w.monkeypatch.setattr(federation_admission, "_validator", SimpleNamespace(
        validate=lambda policy: SimpleNamespace(valid=True, submitted_hash="3" * 64, violations=[], warnings=[])))
    p = await w.peer()
    await w.compliance(p, policy_json={"a": 1})
    await w.call("POST", "/api/v1/admin/federation/policy-update-request",
                 {"peer_did": p.discovery_auth_info["operator_did"], "proposed_policy_json": {"a": 2}, "change_summary": w.typed})


@door("OperatorCliAction", word="action", by="operator")
async def an_operators_tool_reports_a_command(w):
    w.typed = w.typed[:64]
    _row, key = await w.licence()
    await w.call("POST", "/api/v1/federation/cli-audit",
                 {"action": w.typed, "cli_version": "1.0", "actor_host": f"host {w.typed}", "actor_user": w.typed, "extra": {"said": w.typed}},
                 headers={"X-Federation-License": key})


@door("FederationLicenseSuspended")
async def a_licence_is_revoked(w):
    row, _key = await w.licence()
    await w.call("POST", f"/api/v1/admin/federation/licenses/{row.id}/revoke", {"reason": w.typed})
    return await w.read(models.FederationLicense, row.id, "revoked_reason")


@door("FederationLicenseSuspended")
async def a_licence_is_suspended(w):
    row, _key = await w.licence()
    await w.call("POST", f"/api/v1/admin/federation/licenses/{row.id}/suspend", {"reason": w.typed})
    return await w.read(models.FederationLicense, row.id, "suspended_reason")


@door("OperatorApplicationRevoked")
async def an_operator_is_revoked(w):
    op = await w.operator()
    await w.call("POST", f"/api/v1/admin/operator-applications/{op.id}/revoke-operator", {"reason": w.typed})
    return await w.read(models.OperatorApplication, op.id, "revoked_reason")


@door("FederationLicenseSuspended")
async def an_operator_is_suspended(w):
    from agentvault_registry.routers import operator_applications
    op = await w.operator()
    row, _key = await w.licence(operator_did=operator_applications._derive_operator_did(op))
    await w.call("POST", f"/api/v1/admin/operator-applications/{op.id}/suspend-operator", {"reason": w.typed})
    return await w.read(models.FederationLicense, row.id, "suspended_reason")


@door("FiatPricingConfigUpdated", word="note")
async def the_prices_are_changed(w):
    await w.call("PUT", "/api/v1/admin/fiat/pricing", {"note": w.typed, "config": {
        "tiers": [{"floor_eur": 1, "avt_per_eur": 2000, "tier_label": "one", "bonus_label": ""}], "min_eur": 1, "max_eur": 500,
        "currency": "EUR"}})
    async with w.maker() as s:
        return (await s.execute(select(models.FiatPricingConfig.note).where(models.FiatPricingConfig.is_active.is_(True)))).scalar_one()


@door("FrameInvitationRejected")
async def an_invitation_is_rejected(w):
    td = f"{uuid.uuid4().hex[:8]}.frame.example"
    inv = await w.add(models.FrameInvitation(
        initiator_trust_domain=td, initiator_bundle_endpoint_url=f"https://{td}:8443/", initiator_name=w.typed, status="pending",
        initiator_federation_endpoint_url=f"https://{td}:8444", initiator_contact_email="ops@example.org", initiator_nonce=uuid.uuid4().hex))
    await w.call("POST", f"/api/v1/admin/federation/frame-invitations/{inv.id}/reject", {"reason": w.typed})
    return await w.read(models.FrameInvitation, inv.id, "rejection_reason")


@door("FrameFederationRevoked", "PeerRegistryDeactivated")
async def a_federation_is_revoked(w):
    from agentvault_registry.routers import frame_invitations

    async def gone(*a):
        return await _ok(), await _ok()
    w.monkeypatch.setattr(frame_invitations, "revoke_spire_federation", gone)
    for name in ("suspend_cross_frame_peer", "suspend_federation_operator_by_spiffe"):
        w.monkeypatch.setattr(frame_invitations.frame_data_plane_sync, name, _ok)
    p = await w.peer(peer_type="frame")
    await w.call("POST", f"/api/v1/admin/federation/frames/{p.id}/revoke", {"reason": w.typed})


@door("RegistryQuarantined")
async def a_registry_is_quarantined(w):
    row = await w.compliance(p := await w.peer())
    await w.call("POST", f"/api/v1/admin/enforcement/registries/{p.id}/quarantine", {"reason": w.typed})
    return await w.read(models.FederatedRegistryCompliance, row.id, "quarantine_reason")


@door("RegistryBlacklisted")
async def a_registry_is_blacklisted(w):
    row = await w.compliance(p := await w.peer())
    await w.call("POST", f"/api/v1/admin/enforcement/registries/{p.id}/blacklist", {"reason": w.typed})
    return await w.read(models.FederatedRegistryCompliance, row.id, "blacklist_reason")


@door("FundingRequestCreated", by="agent")
async def an_agent_asks_for_funds(w):
    a = await w.agent()
    got = await w.call("POST", "/api/v1/funding/request", {"amount": "5", "reason": w.typed}, agent=a)
    return await w.read(models.FundingRequest, got["id"], "reason")


@door("FundingRequestRejected")
async def a_funding_request_is_rejected(w):
    a = await w.agent()
    row = await w.add(models.FundingRequest(requester_did=a.did, requested_amount=Decimal(5), reason="a reason of its own",
                                             status=models.FundingRequestStatus.PENDING.value))
    await w.call("POST", f"/api/v1/admin/funding/{row.id}/reject", {"reason": w.typed})
    return await w.read(models.FundingRequest, row.id, "rejection_reason")


@door("ReputationChanged", by="agent")
async def an_agent_says_why_it_is_satisfied(w):
    from agentvault_registry.routers import reputation_signal
    payer, rated = await w.agent(), await w.agent()

    async def submit(**kw):
        return {"success": True, "affected_agent_did": rated.did, "new_reputation_score": 7}
    w.monkeypatch.setattr(reputation_signal, "get_teg_client", lambda: SimpleNamespace(submit_reputation_signal=submit))
    await w.call("POST", f"/api/v1/token/{uuid.uuid4()}/reputation-signal", {"signal_value": 1, "reason": w.typed}, agent=payer)


@door("StakeForceUnstaked")
async def an_agents_locks_are_released(w):
    from agentvault_registry.routers import enforcement_admin
    from agentvault_registry.services import force_unstake, funds_hold, slash_order
    a = await w.agent(staked_balance=100, liquid_balance=0)
    lock = await w.add(models.Stake(id=str(uuid.uuid4()), agent_id=a.id, agent_did=a.did, amount=Decimal(100), staked_at=NOW))

    async def balances(did):
        return Decimal(0), Decimal(100)

    async def moved(*_a, **_kw):
        return slash_order.Receive(True, tx_id="tx", new_source_balance=Decimal(50))
    service = force_unstake.ForceUnstakeService()
    service.teg_client = SimpleNamespace(get_balances_admin=balances, unlock_tokens=_nothing)
    w.monkeypatch.setattr(enforcement_admin, "get_force_unstake_service", lambda: service)
    w.monkeypatch.setattr(funds_hold, "slash_gate", _nothing)
    w.monkeypatch.setattr(slash_order, "move_to_treasury", moved)
    await w.call("POST", f"/api/v1/admin/enforcement/agents/{a.did}/slash-stake", {"amount": 10, "reason": w.typed})
    async with w.maker() as s:
        return json.dumps((await s.execute(select(models.StakeTransaction.transaction_metadata)
                                           .where(models.StakeTransaction.stake_id == lock.id))).scalar_one())


def _ledger(w, **answers):
    """The ledger's service: answers[the path's last part] for each call; what it was sent is in w.ledger."""
    w.ledger = []

    def answer(request):
        last = request.url.path.rsplit("/", 1)[-1]
        w.ledger.append((last, json.loads(request.content or b"{}")))
        return httpx.Response(200, json=answers[last.replace("-", "_")])

    class Client(Caller):
        def __init__(self, *a, **kw):
            super().__init__(transport=httpx.MockTransport(answer))
    w.monkeypatch.setattr(httpx, "AsyncClient", Client)


@door("TokensIssued", table=MOVES)
async def units_are_issued(w):
    a = await w.agent()
    _ledger(w, issue={"transaction_id": f"tx-{uuid.uuid4().hex}", "new_target_balance": "5"})
    await w.call("POST", "/api/v1/teg/treasury/mint", {"target_agent_did": a.did, "amount": "5", "reason": w.typed})
    assert (await w.emitted("TokensIssued"))["data"]["reason"] == "manual"
    return w.ledger[-1][1]["reason"]        # the ledger keeps it on the issue's own row


@door("TreasurySlashReceived", table=MOVES)
async def units_go_back_to_the_treasury(w):
    a = await w.agent()
    _ledger(w, receive={"transaction_id": f"tx-{uuid.uuid4().hex}", "new_treasury_balance": "5", "new_source_balance": "1"})
    await w.call("POST", "/api/v1/teg/treasury/receive",
                 {"source_agent_did": a.did, "amount": "5", "reason": w.typed, "reference_id": w.typed})
    assert (await w.emitted("TreasurySlashReceived"))["data"]["reason"] == "manual"


@door("CrossTEGTreasuryFunded", table=MOVES)
async def a_partners_treasury_is_funded(w):
    from agentvault_registry.routers import teg_integration as ti

    async def target(*_a):
        return "https://ledger.example", "teg-b"
    w.monkeypatch.setattr(ti, "fund_origin_allowed", lambda *a: True)
    w.monkeypatch.setattr(ti, "_resolve_peer_target_for_cross_teg_fund", target)
    w.monkeypatch.setattr(ti, "_assert_cross_teg_fund_peer_may_receive", _nothing)
    _ledger(w, balance={"balance": "1000", "treasury_did": "did:theprotocol:treasury"},
            cross_teg_fund_send={"transaction_id": "tx", "new_treasury_balance": "995", "peer_response": {}})
    await w.call("POST", "/api/v1/teg/treasury/cross-teg-fund", {"target_registry": "Partner", "amount": "5", "reason": w.typed})
    return w.ledger[-1][1]["reason"]


# =========================================================================================================== the table
def _public(event):
    """The event as the live socket and the public feed pass it on."""
    shown = {k: event[k] for k in ("event_type", "aggregate_id", "aggregate_type", "data")}
    return json.dumps(withhold_personal_ids({"type": "event", "data": {"id": "e-1", **shown}}), default=str)


@pytest.mark.parametrize("act, events, word, by", DOORS + MOVES)
async def test_the_text_is_kept_with_the_act_and_no_event_carries_it(w, act, events, word, by):
    record = await act(w)
    told = [await w.emitted(kind) for kind in events]
    for e in w.sent:
        assert w.typed not in e["said"], f"{e['event_type']} carries what was typed: {e['said']}"
    for e in told:
        assert "@" not in e["said"], f"{e['event_type']} carries an address: {e['said']}"
        row = e["row"]
        assert row, f"{e['event_type']} names no row of the audit log that stood when it was sent: {e['data']}"
        assert row["words"][word] == w.typed
        assert row["actor_type"] == by and row["actor_id"] == {
            "admin": str(w.caller.id), "agent": getattr(w.agent_caller, "did", None)}.get(by, row["actor_id"])
        (shown,) = await act_words.beside([{"event_type": e["event_type"], "data": e["data"]}])
        assert shown["words"][word] == w.typed
        assert shown["by"] == (w.caller.email if by == "admin" else row["actor_id"])
        assert w.typed not in _public(e) and "@" not in _public(e)
    if record is not None:
        assert w.typed in record, f"the act's own record keeps the text: {record!r}"


@pytest.mark.parametrize("act, events, word, by", DOORS)
async def test_an_act_whose_commit_fails_leaves_no_row_and_no_event(w, act, events, word, by):
    w.failing = True
    with pytest.raises(Stopped):
        await act(w)
    left = asyncio.all_tasks() - {asyncio.current_task()}
    if left:
        await asyncio.wait(left, timeout=5)                              # what the act left running is done
    assert [e["event_type"] for e in w.sent if e["event_type"] in events] == []
    assert await w.rows_with(w.typed[:32]) == []


@pytest.mark.parametrize("act, events, word, by", MOVES)
async def test_units_that_moved_stay_moved_when_the_log_is_away_and_the_event_says_neither(w, act, events, word, by):
    from agentvault_registry import database

    def away():
        raise RuntimeError("the database is away")
    w.monkeypatch.setattr(database, "AsyncSessionLocal", away)           # what the row's own transaction is opened with
    await act(w)
    (kind,) = events
    e = await w.emitted(kind)
    assert e["data"]["audit_id"] is None and w.typed not in e["said"]
    assert await w.rows_with(w.typed[:32]) == []


# =============================================================================================== a caller without an account
SEEN, CLAIMED = "203.0.113.9", "198.51.100.7"           # where our own edge saw the call come from, and what the caller wrote before it


async def _from_outside(w, path, **sent):
    over = httpx.ASGITransport(app=w.app, raise_app_exceptions=False, client=(SEEN, 4711))
    async with Caller(transport=over, base_url="https://here.example", headers={"X-Forwarded-For": f"{CLAIMED}, {SEEN}"}) as c:
        return await c.post(path, **sent)


async def a_frame_asks_to_federate(w):
    from agentvault_registry import security
    from agentvault_registry.routers import frame_invitations

    class Answers:
        async def probe_bundle_endpoint(self, url, **kw):
            return True, None
    mails = []
    w.monkeypatch.setattr(frame_invitations, "get_frame_trust_manager", Answers)
    w.monkeypatch.setattr(frame_invitations, "_send_themed_email_fnf", lambda **mail: mails.append(mail["context"]))
    w.app.dependency_overrides[security.get_current_developer_optional] = lambda: None
    td = f"{uuid.uuid4().hex[:8]}.frame.example"
    r = await _from_outside(w, "/api/v1/federation/frame-invitations", json={
        "trust_domain": td, "name": w.typed, "contact_email": "ops@example.org", "initiator_nonce": uuid.uuid4().hex,
        "bundle_endpoint_url": f"https://{td}:8443/", "federation_endpoint_url": f"https://{td}:8444"})
    assert r.status_code == 201, r.text
    assert [(m["initiator_name"], m["source_ip"]) for m in mails] == [(w.typed, SEEN)], "the administrators' mail says both"
    asked = r.json()["id"]
    return {name: await w.read(models.FrameInvitation, asked, name) for name in ("initiator_name", "initiator_ip")}


async def a_payment_message_is_refused(w):
    """Its record has no model, so the migration that made the table makes it here."""
    from agentvault_registry.routers import fiat_onramp
    from agentvault_registry.services.fiat_providers.mollie_provider import MollieProvider
    make = runpy.run_path(str(pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0051_fiat_webhook_logs.py"))["upgrade"]

    def table(conn):
        with Operations.context(MigrationContext.configure(conn)):
            make()
    async with w.maker() as s:
        await (await s.connection()).run_sync(table)
        await s.commit()
    for name in ("FIAT_GENESIS_REGISTRY", "FIAT_ONRAMP_ENABLED"):
        w.monkeypatch.setenv(name, "true")
    w.monkeypatch.setattr(fiat_onramp, "get_provider", lambda name: MollieProvider())
    w.monkeypatch.setattr(fiat_onramp, "AsyncSessionLocal", w.maker)
    w.app.include_router(fiat_onramp.router)
    r = await _from_outside(w, "/api/v1/fiat/webhook/mollie", content=w.typed)
    assert r.status_code == 401, r.text
    async with w.maker() as s:
        error, came_from = (await s.execute(text("SELECT error_detail, host(source_ip) FROM fiat_webhook_logs WHERE error_detail LIKE :w"),
                                            {"w": f"%{w.typed}%"})).one()
    return {"error": error, "source_ip": came_from}


@pytest.mark.parametrize("act, kind, typed, address", [
    (a_frame_asks_to_federate, "FrameInvitationRequested", "initiator_name", "initiator_ip"),
    (a_payment_message_is_refused, "FiatProviderSignatureFailed", "error", "source_ip")])
async def test_what_a_caller_without_an_account_typed_and_where_they_called_from_is_on_the_record_and_in_no_event(
        w, act, kind, typed, address):
    record = await act(w)
    assert w.typed in record[typed] and record[address] == SEEN, record
    e = await w.emitted(kind)
    for event in w.sent:
        assert not [said for said in (w.typed, SEEN, CLAIMED) if said in event["said"]], event["said"]
    assert not {typed, address} & set(e["data"])
    stored = {**e, "data": {**e["data"], **record}}                      # as an earlier release wrote it
    shown = json.loads(_public(stored))["data"]["data"]
    assert shown == {**json.loads(json.dumps(e["data"], default=str)), typed: WORDS_WITHHELD, address: WORDS_WITHHELD}


# ============================================================================================ the person concerned is told
def _reactor(name):
    import importlib

    from agentvault_registry.background_tasks import reactor_base
    reactor_base._registered_leader_keys.discard(f"reactor_{name}")          # one per process, and each test makes its own
    module = importlib.import_module(f"agentvault_registry.background_tasks.reactor_{name}")
    (cls,) = [v for k, v in vars(module).items() if k.endswith("Reactor") and k != "EventStoreReactor" and isinstance(v, type)]
    return module, cls


async def _handle(w, name, event):
    """The reactor takes the event as the store hands it over, and w.hooks holds what left it for a person's webhooks."""
    module, cls = _reactor(name)
    if hasattr(module, "AsyncSessionLocal"):     # a module imported before this world holds the registry's own maker
        w.monkeypatch.setattr(module, "AsyncSessionLocal", w.maker)
    for helper in ("dispatch_webhook_event", "dispatch_webhook_for_agents"):
        async def out(event_type, event_data, to=None, *, source_label="", developer_id=None):
            w.hooks.append((event_type, event_data, developer_id if to is None else to))
        if hasattr(module, helper):
            w.monkeypatch.setattr(module, helper, out)
    for helper in ("block_agent_on_teg", "unblock_agent_on_teg", "send_reactor_email", "get_developer_email_for_agent"):
        if hasattr(module, helper):
            w.monkeypatch.setattr(module, helper, _nothing)
    for helper in ("block_agent_on_remote_frames", "unblock_agent_on_remote_frames"):
        async def nobody(*a, **kw):
            return {"attempted": 0, "successful": 0}
        if hasattr(module, helper):
            w.monkeypatch.setattr(module, helper, nobody)
    from agentvault_registry.routers import websocket
    w.toasts = []

    async def toast(**kw):
        w.toasts.append(kw)
    w.monkeypatch.setattr(websocket, "broadcast_notification", toast)
    w.hooks.clear()
    await cls().handle_event(json.loads(json.dumps(event["data"], default=str)))


TOLD = [
    (an_agent_is_suspended, "AgentSuspended", "agent_suspended", "agent.suspended", "reason", ("actor_email",)),
    (an_agent_is_reinstated, "AgentReinstated", "agent_reinstated", "agent.reinstated", "prior_reason", ("actor_email",)),
    (an_account_is_suspended, "DeveloperSuspended", "developer_suspended", "developer.suspended", "reason", ("actor_email", "target_email")),
    (an_account_is_reinstated, "DeveloperReinstated", "developer_reinstated", "developer.reinstated", "prior_reason",
     ("actor_email", "target_email")),
    (an_administrator_revokes_an_attestation, "AttestationRevoked", "attestation_revoked", "attestation.revoked", "revoked_reason", ()),
]


@pytest.mark.parametrize("act, kind, reactor, hook, word, addresses", TOLD, ids=[t[3] for t in TOLD])
async def test_the_persons_own_webhook_says_what_it_said_before(w, act, kind, reactor, hook, word, addresses):
    await act(w)
    event = await w.emitted(kind)
    assert w.typed not in event["said"] and "@" not in event["said"]
    await _handle(w, reactor, event)
    sent = [data for name, data, _to in w.hooks if name == hook]
    assert sent and sent[0][word] == w.typed
    for name in addresses:
        assert sent[0][name] == (w.caller.email if name == "actor_email" else await w.read(
            models.Developer, event["data"]["target_developer_id"], "email"))


async def test_the_reason_of_a_suspended_account_goes_with_the_messages_for_its_agents_and_to_that_person_alone(w):
    await an_account_is_suspended(w)
    event = await w.emitted("DeveloperSuspended")
    person, stranger = event["data"]["target_developer_id"], await w.agent()
    event["data"]["cascade_results"].append({"agent_did": stranger.did})      # an event can name any agent
    await _handle(w, "developer_suspended", event)
    agents = [(data, to) for name, data, to in w.hooks if name == "agent.suspended"]
    assert len(agents) == 2 and [to for _data, to in agents] == [person, person]
    for data, _to in agents:
        assert data["reason"] == w.typed and "@" not in json.dumps({k: v for k, v in data.items() if k != "reason"}, default=str)


ASKED = (an_agent_asks_for_funds, "FundingRequestCreated", "funding_request_created", "", "reason", ())


@pytest.mark.parametrize("whose", ["another subject's", "another registry's", "another act's"])
@pytest.mark.parametrize("act, kind, reactor, hook, word, addresses", [*TOLD, ASKED], ids=[t[2] for t in (*TOLD, ASKED)])
async def test_an_event_that_names_a_row_which_is_not_its_own_gets_neither_words_nor_addresses(
        w, whose, act, kind, reactor, hook, word, addresses):
    """The ids of the rows are on the public feed and other registries write to the same store. The words of a row go with an
    event of the act and the subject the row itself names, written by this registry; any other event gets nothing of it."""
    await act(w)
    event = await w.emitted(kind)
    if whose == "another subject's":
        other = await w.agent()                                               # an agent and an account of somebody else
        theirs = {"target_agent_did": other.did, "agent_did": other.did, "target_developer_id": other.creator_developer_id,
                  "request_id": str(uuid.uuid4())}
        changed = {k: theirs.get(k, v) for k, v in event["data"].items()}
        assert changed != event["data"]
        event["data"] = changed
    elif whose == "another registry's":
        event["data"] = {**event["data"], "_foreign_frame_id": "there.example"}
    else:
        async with w.maker() as s:
            await s.execute(text("UPDATE security_audit_logs SET action = 'admin.another.act' WHERE id = :i"), {"i": event["data"]["audit_id"]})
            await s.commit()
    await _handle(w, reactor, event)
    told = json.dumps([w.hooks, w.toasts], default=str)
    assert w.typed not in told and "@" not in told
    assert [name for name, _d, _to in w.hooks if name.startswith("developer.")] == [], "and no account is told by such an event"
    if hook.startswith("agent."):
        # V0691 90-SM: a network speaks for its own agents alone, so another network's copy about an agent registered here is no act here
        told_of_it = hook in [name for name, _d, _to in w.hooks]
        assert told_of_it == (whose != "another registry's"), "an agent's own program is told of the act, without words"


async def test_administrators_read_why_an_agent_asks_for_funds(w):
    await an_agent_asks_for_funds(w)
    await _handle(w, "funding_request_created", await w.emitted("FundingRequestCreated"))
    (toast,) = w.toasts
    assert w.typed[:60] in toast["message"] and toast["audience"] == "admin_treasury"


@pytest.mark.parametrize("act, kind, reactor, hook, word, addresses", TOLD, ids=[t[3] for t in TOLD])
async def test_an_event_of_another_registry_tells_the_act_and_no_words(w, act, kind, reactor, hook, word, addresses):
    """An operator writes to the store of its parent: the row it names is in the operator's own log, and its account numbers are the
    operator's own. Nobody here is told by such a number; an agent is told by its own name, without words."""
    await act(w)
    event = await w.emitted(kind)
    event["data"] = {**event["data"], "audit_id": str(uuid.uuid4())}
    await _handle(w, reactor, event)
    assert w.typed not in json.dumps(w.hooks, default=str) and "@" not in json.dumps(w.hooks, default=str)
    assert [name for name, _d, _to in w.hooks if name.startswith("developer.")] == []
    if hook.startswith("agent."):
        assert hook in [name for name, _d, _to in w.hooks]


@pytest.mark.parametrize("reactor, kind, word", [
    ("emission_policy_updated", "EventEmissionPolicyUpdated", "description"), ("frame_federation_revoked", "FrameFederationRevoked", "reason"),
    ("operator_application_revoked", "OperatorApplicationRevoked", "reason")])
async def test_what_every_subscriber_is_sent_holds_no_text_of_an_older_event(w, reactor, kind, word):
    w.monkeypatch.delenv("TEG_ADMIN_API_KEY", raising=False)       # no ledger to ask
    await _handle(w, reactor, {"data": {"operator_name": "Nobody", "trust_domain": "x.example", word: w.typed}})
    ((_name, sent, to),) = w.hooks
    assert to is None and sent[word] == "[text withheld]" and w.typed not in json.dumps(sent)
    await _handle(w, reactor, {"data": {"operator_name": "Nobody", word: "administrator"}})
    ((_name, sent, _to),) = w.hooks
    assert sent[word] == "administrator", "a code of the registry's own is passed on"


# ================================================================================================ the pages that show it
@pytest.fixture
async def store(w):
    """An event store on this machine that answers every read with `store.events`, as the real one shapes its answers."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    out, w.by_kind = SimpleNamespace(events=[]), False

    async def answer(request):
        if "/projections/" in request.path:
            return web.json_response({})
        wanted = request.query.get("event_type") if w.by_kind else None
        events = [e for e in out.events if wanted in (None, e["event_type"])]
        return web.json_response({"events": events, "count": len(events)} if "/forensics/" in request.path else events)
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", answer)
    server = TestServer(app)
    await server.start_server()
    out.url = str(server.make_url("/")).rstrip("/")
    w.monkeypatch.setenv("EVENT_STORE_URL", out.url)
    from agentvault_registry.routers import admin_cicd, consul_admin, developers, federation_topology
    w.monkeypatch.setattr(consul_admin, "settings", SimpleNamespace(EVENT_STORE_URL=out.url))
    w.app.include_router(federation_topology.router, prefix="/api/v1")
    w.app.include_router(developers.router, prefix="/api/v1")
    w.app.include_router(admin_cicd.router, prefix="/api/v1")

    def put(*events):
        out.events[:] = [{"id": i + 1, "timestamp": NOW.isoformat(), "source_service": "registry", "version": 1,
                          **json.loads(json.dumps({k: e[k] for k in ("event_type", "aggregate_id", "aggregate_type", "data")}, default=str))}
                         for i, e in enumerate(events)]
    out.put = put
    yield out
    await server.close()


def _events(body):
    return body if isinstance(body, list) else body["events"]


async def test_every_administrators_page_shows_the_text_and_who_typed_it(w, store):
    await a_registry_is_quarantined(w)
    kept = await w.emitted("RegistryQuarantined")
    store.put(kept)
    person, p = await w.account(), await w.peer()
    for path in ("/api/v1/admin/events/search", "/api/v1/admin/events/aggregate/x", "/api/v1/admin/forensics/search",
                 "/api/v1/admin/forensics/trace/x", f"/api/v1/admin/developers/{person.id}/activity",
                 f"/api/v1/admin/federation/topology/peers/{p.id}/events", "/api/v1/admin/federation/local-events",
                 "/api/v1/admin/federation/compliance/events"):
        shown = _events(await w.call("GET", path))
        assert shown, path
        assert shown[0]["words"] == {"reason": w.typed} and shown[0]["by"] == w.caller.email, path
        assert shown[0]["data"] == json.loads(json.dumps(kept["data"], default=str)), f"{path}: the stored event is shown as it is"


async def test_the_treasurys_page_counts_issues_by_the_reason_that_was_typed(w, store):
    await units_are_issued(w)
    w.monkeypatch.setattr(httpx, "AsyncClient", Caller)
    issued = await w.emitted("TokensIssued")
    before = {**issued, "data": {**issued["data"], "audit_id": None, "reason": "an older reason", "amount": "2"}}
    store.put(issued, before)
    w.by_kind = True
    page = await w.call("GET", "/api/v1/admin/treasury/aggregate?period=all")
    assert page["mints_by_reason"] == {w.typed: "5", "an older reason": "2"}
    assert sorted(m["reason"] for m in page["recent_mints"]) == sorted([w.typed, "an older reason"])


async def test_a_person_reads_what_was_typed_about_their_own_agent_and_nobody_elses(w, store):
    admin = w.caller
    await an_agent_is_suspended(w)
    event = await w.emitted("AgentSuspended")
    did = event["data"]["target_agent_did"]
    other = await w.agent()
    event["data"] = {**event["data"], "beside": other.did}       # an event the other person's page shows as well
    store.put(event)
    for mine, whose in ((True, did), (False, other.did)):
        owner = await w.read_owner(whose)
        w.caller = owner
        for path in ("/api/v1/developers/me/activity", f"/api/v1/developers/me/activity?agent_did={whose}"):
            (shown,) = (await w.call("GET", path))["events"]
            assert shown.get("words") == ({"reason": w.typed} if mine else None), (path, mine)
            assert "by" not in shown and admin.email not in json.dumps(shown), "nobody's address is shown to a person"


@pytest.mark.parametrize("act, kind", [(a_funding_request_is_rejected, "FundingRequestRejected"), (an_account_is_suspended, "DeveloperSuspended")])
async def test_a_person_reads_why_their_request_was_refused_and_why_their_account_was_suspended(w, store, act, kind):
    admin = w.caller
    await act(w)
    event = await w.emitted(kind)
    did = event["data"].get("requester_did") or event["data"]["cascade_results"][0]["agent_did"]
    store.put(event)
    w.caller = await w.read_owner(did)
    paths = ("/api/v1/developers/me/activity", f"/api/v1/developers/me/activity?agent_did={did}")
    for path in paths:
        (shown,) = (await w.call("GET", path))["events"]
        assert shown["words"] == {"reason": w.typed} and admin.email not in json.dumps(shown), path
    if kind == "DeveloperSuspended":                                          # the words are about the person, not about the agent
        w.caller = await w.account()
        async with w.maker() as s:
            await s.execute(text("UPDATE agents SET creator_developer_id = :o WHERE did = :d"), {"o": w.caller.id, "d": did})
            await s.commit()
        for path in paths:
            (shown,) = (await w.call("GET", path))["events"]
            assert "words" not in shown, f"{path}: the agent's next owner does not read them"


@pytest.mark.parametrize("typed", [True, False])
async def test_the_reference_of_an_offense_is_on_its_record_and_in_the_event_only_as_an_id(w, typed):
    a, said = await w.agent(), w.typed if typed else "DSP-2026-11.4"
    await w.call("POST", f"/api/v1/admin/enforcement/agents/{a.did}/record-offense", {"reference": said})
    event = await w.emitted("EnforcementActionCreated")
    assert event["data"]["dispute_id"] == (None if typed else said)
    assert all(w.typed not in e["said"] and "@" not in e["said"] for e in w.sent)
    recent = (await w.call("GET", f"/api/v1/admin/enforcement/agents/{a.did}/status"))["recent_actions"]
    assert [(r["id"], r["trigger_reference"]) for r in recent] == [(event["data"]["action_id"], said)], "an administrator reads it there"


async def test_an_offense_recorded_by_hand_keeps_a_row_that_names_the_administrator_and_what_was_typed(w):
    """V0688 87-FU: the record's reference was kept on the action and nowhere an auditor reads who recorded it."""
    admin = w.caller
    a = await w.agent()
    await w.call("POST", f"/api/v1/admin/enforcement/agents/{a.did}/record-offense", {"reference": w.typed})
    (row,) = await w.rows_with(w.typed)
    assert row.action == "admin.enforcement.offense_recorded"
    async with w.maker() as s:
        got = (await s.execute(text("SELECT actor_id, target_id FROM security_audit_logs WHERE id = :i"), {"i": row.id})).one()
    assert (got.actor_id, got.target_id) == (str(admin.id), a.did)


async def test_an_offense_against_an_agent_that_is_not_here_keeps_no_row(w):
    w.failing = False
    r = None
    async with Caller(transport=httpx.ASGITransport(app=w.app, raise_app_exceptions=False), base_url="https://here.example") as c:
        r = await c.request("POST", "/api/v1/admin/enforcement/agents/did:theprotocol:nobody/record-offense", json={"reference": w.typed})
    assert r.status_code == 404
    assert await w.rows_with(w.typed) == []


async def test_a_reference_over_200_is_refused_at_the_door_with_the_number(w):
    a = await w.agent()
    async with Caller(transport=httpx.ASGITransport(app=w.app, raise_app_exceptions=False), base_url="https://here.example") as c:
        r = await c.request("POST", f"/api/v1/admin/enforcement/agents/{a.did}/record-offense", json={"reference": "x" * 201})
    assert r.status_code == 422 and "200" in r.text


async def test_the_audit_log_finds_the_row_an_event_names_whatever_its_age(w, store):
    await a_registry_is_blacklisted(w)
    named = (await w.emitted("RegistryBlacklisted"))["data"]["audit_id"]
    async with w.maker() as s:
        await s.execute(text("UPDATE security_audit_logs SET timestamp = now() - interval '300 days' WHERE id = :i"), {"i": named})
        await s.commit()
    got = await w.call("GET", f"/api/v1/admin/audit-logs?audit_id={named}")
    (row,) = got["items"]
    assert row["id"] == named and json.loads(row["details"])["words"] == {"reason": w.typed} and got["window_hours"] is None
    assert named not in [r["id"] for r in (await w.call("GET", "/api/v1/admin/audit-logs"))["items"]]
    assert (await w.call("GET", f"/api/v1/admin/audit-logs?audit_id={uuid.uuid4()}"))["items"] == []


# ================================================================================================== the federation suite
async def test_the_federation_suite_finds_each_event_of_an_account_by_the_account_it_is_about(w):
    """The suite's row acts on an account it made and looks for the events in the store. It ran on the words it had typed, and no
    event holds them now: driven here with the doors' real events, it finds them all, and none of another account's."""
    from agentvault_registry import email_utils
    from agentvault_registry.api_tests.federation_suite.tests import test_event_emission_matrix as suite
    w.monkeypatch.setattr(email_utils, "send_password_reset_email", _nothing)
    person = await w.account()

    async def rest(rig, method, path, *, body=None, jwt=None, label=None, params=None):
        async with Caller(transport=httpx.ASGITransport(app=w.app), base_url="https://here.example") as c:
            r = await c.request(method, path, json=body)
        return r.status_code, r.json()

    async def stored(rig, kind, limit=60, label=None):
        return [{"event_type": kind, "aggregate_id": e["aggregate_id"] + w.moved, "data": json.loads(json.dumps(e["data"], default=str))}
                for e in w.sent if e["event_type"] == kind]

    async def made(rig, tag):
        return {"id": person.id, "email": person.email, "name": person.name, "password": "x", "marker": w.typed[-8:]}

    async def once(*, predicate, capture_state, **_kw):
        return SimpleNamespace(passed=await predicate(), state=capture_state())
    for name, double in (("_rest", rest), ("_events_of_type", stored), ("_new_developer", made)):
        w.monkeypatch.setattr(suite, name, double)
    w.moved = ""
    got = await suite.test_developer_admin_lifecycle_events(SimpleNamespace(assert_within=once))
    assert got.passed, got.state["missing"]
    assert {"DeveloperSuspended", "DeveloperReinstated", "ProvisioningGifted", "DeveloperAdminFlagsChanged"} <= set(got.state["seen"])
    w.moved = "0"                                                             # the same events, about account 120 and not 12
    got = await suite.test_developer_admin_lifecycle_events(SimpleNamespace(assert_within=once))
    assert not got.passed and got.state["missing"] == sorted(got.state["seen"])
