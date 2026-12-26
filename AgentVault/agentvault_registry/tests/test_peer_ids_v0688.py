"""V0688 87-FU2, Part B: an event names the account that acted by the account's id, never by its address.

An event is stored for good, is sent to other registries and is shown to the public. Before V0688 nineteen places put an
administrator's, an invitee's or a customer's address into one (the places the 87-EV scan listed as "an address in an event
without a typed text"). Now each names an id, an administrator's page puts the address beside the event again (`by`, from the
account), and no reader of an event lost what it read:

  1. act_words.beside: for every event type in ACTOR_FIELD an administrator's page gets the account's address in `by`, an account
     that is gone is named by its number, an event that names a row of the log, that another registry wrote or that the bridge
     brought is left as it is, and a person's own page never gets an address.
  2. The emitters: AgentMtlsRevoked, the admin actions on accounts and agents, the diagnostics, the quarantine lift.
  3. The source: no event of the package carries an address-shaped value (the scan's address group is empty and stays so), each
     event type of ACTOR_FIELD names its field where it is written, the fiat settlement event carries no address while the push
     to the operator keeps it, and the admission event names no administrator.
  4. A reader that was sent an address by an event of before V0688 still reads it.

No database: the accounts are a double. (tests/test_peer_ids_v0688_db.py: the quarantine lift and the organization's trail.)
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import json
import re
import time
from types import SimpleNamespace

import pytest

from agentvault_registry.core import actor_fields
from agentvault_registry.services import act_words
from tests import _event_texts

OWN = "Sandbox Alpha@sbx-alpha.example"
OPERATOR = "cloud-op-sbxalphaop@sbx-alpha.example"


@pytest.fixture(autouse=True)
def _this_registry(monkeypatch):
    """This registry is named (REGISTRY_NAME) and has a trust domain: the writer an event names is compared with it."""
    monkeypatch.setenv("REGISTRY_NAME", "Sandbox Alpha")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sbx-alpha.example")


class People:
    """The accounts' addresses, as `act_words._addresses` asks for them; counts how often the log was asked."""

    def __init__(self, *people):
        self.people, self.asked = people, 0

    async def execute(self, query):
        self.asked += 1
        return SimpleNamespace(all=lambda: list(self.people))


ADMIN = (4, "admin@example.org")


def _event(kind, writer=OWN, **data):
    """An event as the event store returns it (services/event_store._db_event_to_pydantic): id, type, aggregate, data, metadata,
    timestamp, version, source_service, idempotency key and seq, and NOTHING that says which registry wrote it (the store has no
    source_operator_id in its answer). The writer is what the emitter put into the data."""
    return {"id": "0b9f5b46-8d3e-4a47-9c0b-3a1f4e5d6c7a", "event_type": kind, "aggregate_id": "did:theprotocol:x",
            "aggregate_type": "Agent", "data": {**data, **({actor_fields.WRITER: writer} if writer else {})}, "metadata": {},
            "timestamp": "2026-12-24T10:00:00Z", "version": 1, "source_service": "registry", "idempotency_key": "k-1", "seq": 7}


# --- 1. a page finds who acted beside the event -----------------------------------------------------------------------------

@pytest.mark.parametrize("kind,field", sorted(act_words.ACTOR_FIELD.items()))
async def test_an_administrators_page_finds_the_address_of_the_account_an_event_names(kind, field):
    db = People(ADMIN)
    stored = _event(kind, **{field: 4})
    shown = await act_words.beside([stored], db=db)
    assert shown == [{**stored, "by": ADMIN[1]}]
    assert "by" not in stored, "the event that was handed in is not changed"


async def test_an_account_that_is_gone_is_named_by_its_number_and_the_id_may_be_a_string():
    shown = await act_words.beside([_event("FundingRequestApproved", approved_by_developer_id="9")], db=People(ADMIN))
    assert shown[0]["by"] == "developer 9"


@pytest.mark.parametrize("event", [
    {"event_type": "AgentSuspended", "data": {"audit_id": "a-1", "actor_developer_id": 4}},        # the log's row names the act
    {"event_type": "DeveloperDeleted", "data": {"actor_developer_id": 4, "_foreign_frame_id": "frame-b"}},   # the bridge brought it
    {"event_type": "OperatorRenamed", "data": {"actor_developer_id": 4}, "source_operator_id": "op-1"},      # an operator's write
    {"event_type": "TokensTransferred", "data": {"actor_developer_id": 4}},                        # an event that never named one
    {"event_type": "DeveloperDeleted", "data": {"actor_developer_id": True}},
    {"event_type": "DeveloperDeleted", "data": {"actor_developer_id": "four"}},
    {"event_type": "DeveloperDeleted", "data": {"actor_developer_id": None}},
    {"event_type": "DeveloperDeleted", "data": None},
])
async def test_an_event_that_does_not_name_an_account_of_this_registry_by_id_is_left_as_it_is(event):
    db = People(ADMIN)
    assert await act_words.beside([event], db=db) == [event]
    assert db.asked <= 1


async def test_an_event_of_before_v0688_still_shows_what_it_says_and_a_persons_page_never_gets_an_address():
    older = _event("RegistryQuarantineLifted", lifted_by="old-admin@example.org", peer_registry_id=3)
    db = People(ADMIN)
    assert await act_words.beside([older], db=db) == [older] and db.asked == 0
    named = _event("RegistryQuarantineLifted", lifted_by_developer_id=4)
    db = People(ADMIN)
    assert await act_words.beside([named], own=["did:theprotocol:agent"], person=4, db=db) == [named] and db.asked == 0


async def test_the_accounts_of_a_whole_page_are_read_once():
    db = People(ADMIN, (5, "other@example.org"))
    shown = await act_words.beside([_event("AgentMtlsRevoked", revoked_by_developer_id=4),
                                    _event("DeveloperForceEmailVerify", actor_developer_id=5),
                                    _event("DeveloperRevokeApiKeys", actor_developer_id=4)], db=db)
    assert [e["by"] for e in shown] == [ADMIN[1], "other@example.org", ADMIN[1]] and db.asked == 1


async def test_an_event_an_operator_wrote_names_the_id_and_its_writer_and_never_an_address_of_this_registry():
    """The case the store's answer cannot tell apart by itself: an operator writes into its parent's store, and its account number 4 is
    not this registry's account 4."""
    db = People(ADMIN)
    stored = _event("AgentSuspended", writer=OPERATOR, actor_developer_id=4)
    shown = await act_words.beside([stored], db=db)
    assert shown == [{**stored, "by": f"developer 4 of {OPERATOR}"}]
    assert db.asked == 0 and ADMIN[1] not in str(shown)


async def test_an_event_that_names_no_writer_is_shown_with_its_id_and_never_with_an_address():
    db = People(ADMIN)
    shown = await act_words.beside([_event("AgentSuspended", writer=None, actor_developer_id=4)], db=db)
    assert shown[0]["by"] == "developer 4" and db.asked == 0


async def test_a_page_of_three_writers_reads_the_accounts_of_this_registrys_own_events_only():
    db = People(ADMIN, (5, "other@example.org"))
    shown = await act_words.beside([_event("AgentSuspended", actor_developer_id=4),
                                    _event("AgentSuspended", writer=OPERATOR, actor_developer_id=5),
                                    _event("AgentSuspended", writer=None, actor_developer_id=5)], db=db)
    assert [e["by"] for e in shown] == [ADMIN[1], f"developer 5 of {OPERATOR}", "developer 5"] and db.asked == 1
    assert "other@example.org" not in str(shown)


async def test_a_registry_with_no_name_takes_no_event_for_its_own(monkeypatch):
    monkeypatch.delenv("REGISTRY_NAME", raising=False)
    db = People(ADMIN)
    shown = await act_words.beside([_event("AgentSuspended", writer="@sbx-alpha.example", actor_developer_id=4)], db=db)
    assert shown[0]["by"] == "developer 4 of @sbx-alpha.example" and db.asked == 0
    assert actor_fields.own_writer_id() == ""


async def test_an_event_of_another_registry_that_names_a_row_of_the_log_is_not_read_by_it():
    """The row id is a uuid and no other registry holds it; the event names its writer too, so it is not even asked for."""
    db = People(ADMIN)
    stored = _event("AgentSuspended", writer=OPERATOR, audit_id="3f2c3a9e-0000-4000-8000-000000000001", actor_developer_id=4)
    shown = await act_words.beside([stored], db=db)
    assert db.asked == 0 and "words" not in shown[0] and shown[0]["by"] == f"developer 4 of {OPERATOR}"


async def test_a_reactor_is_told_nothing_by_an_event_another_registry_wrote():
    data = {"audit_id": "3f2c3a9e-0000-4000-8000-000000000001", actor_fields.WRITER: OPERATOR, "actor_developer_id": 4}
    told, own = await act_words.told(data, act="agent.suspended", about="did:x", actor_as="actor_email", db=People(ADMIN))
    assert own is False and "actor_email" not in told
    told, own = await act_words.told({"actor_developer_id": 4, actor_fields.WRITER: OPERATOR}, act="agent.suspended", about="did:x")
    assert own is False


def test_the_writer_is_this_registrys_name_and_trust_domain(monkeypatch):
    assert actor_fields.own_writer_id() == OWN
    monkeypatch.delenv("SPIRE_TRUST_DOMAIN", raising=False)
    assert actor_fields.own_writer_id() == "Sandbox Alpha"
    monkeypatch.setenv("REGISTRY_NAME", "   ")
    assert actor_fields.own_writer_id() == ""


@pytest.mark.parametrize("kind", sorted(actor_fields.ACTOR_FIELD))
def test_an_event_that_names_the_acting_account_is_stamped_with_its_writer(kind):
    assert actor_fields.stamped(kind, {"x": 1}) == {"x": 1, actor_fields.WRITER: OWN}


def test_any_other_event_and_an_event_with_a_writer_are_as_they_are(monkeypatch):
    data = {"x": 1}
    assert actor_fields.stamped("TokensTransferred", data) is data
    named = {"x": 1, actor_fields.WRITER: OPERATOR}
    assert actor_fields.stamped("AgentSuspended", named) is named
    assert actor_fields.stamped("AgentSuspended", None) is None
    monkeypatch.delenv("REGISTRY_NAME")
    assert actor_fields.stamped("AgentSuspended", data) is data


class _Resp:
    status = 200

    async def text(self):
        return ""

    async def json(self):
        return {"id": "e1", "event_id": "e1"}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    def __init__(self):
        self.bodies = []

    def post(self, url, data=None, headers=None):
        self.bodies.append(json.loads(data))
        return _Resp()


async def _noop(*a, **k):
    return None


@pytest.mark.parametrize("kind, writer_named", [("AgentSuspended", True), ("AgentMtlsRevoked", True), ("TokensTransferred", False)])
async def test_the_emitter_puts_its_registry_into_the_events_that_name_an_account_by_its_id(monkeypatch, kind, writer_named):
    """The real EventEmitter.emit: what leaves for the store carries the writer for these types, and the caller's dict is not changed."""
    from agentvault_registry import event_emitter as ee
    monkeypatch.setattr(ee, "_emission_policy_cache_ts", time.monotonic())
    em = object.__new__(ee.EventEmitter)
    em.session, em.source_service, em.federation_operator_id, em.event_store_url = _Session(), "registry", None, "http://store"
    em._auth_headers = lambda: {}
    em._refresh_ssl_if_needed = em._ensure_session = em._broadcast_to_ws = _noop
    given = {"agent_did": "did:x", "actor_developer_id": 4}
    await em.emit(event_type=kind, aggregate_id="did:x", data=given, idempotency_key="k-1", max_retries=1)
    (sent,) = em.session.bodies
    assert (sent["data"].get(actor_fields.WRITER) == OWN) is writer_named
    assert given == {"agent_did": "did:x", "actor_developer_id": 4}


# --- 2. the emitters --------------------------------------------------------------------------------------------------------

class Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)
        return True

    def emit_background(self, **kw):
        self.received.append(kw)


def _no_address(data):
    return not [v for v in data.values() if isinstance(v, str) and re.search(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", v)]


async def test_agent_mtls_revoked_names_the_administrator_by_id_and_a_system_by_its_name():
    from agentvault_registry.event_emitter import EventEmitter
    seen = []
    fake = SimpleNamespace(emit=None)

    async def emit(**kw):
        seen.append(kw)
        return True
    fake.emit = emit
    send = EventEmitter.emit_agent_mtls_revoked
    from datetime import datetime, timezone
    began = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)       # each end of an enrollment names which enrollment it ends (87-KS)
    await send(fake, agent_did="did:a", spiffe_id="spiffe://x", reason="admin_revocation", revoked_by_developer_id=4, enrolled_at=began)
    await send(fake, agent_did="did:a", spiffe_id="spiffe://x", reason="revocation_drill", revoked_by="canary_revocation_drill_worker", enrolled_at=began)
    await send(fake, agent_did="did:a", spiffe_id="spiffe://x", reason="agent_unenroll", enrolled_at=None)
    assert [c["idempotency_key"] for c in seen] == [f"mtls_revoked:did:a:{began.isoformat()}"] * 2 + ["mtls_revoked:did:a:spiffe://x"]
    admin, system, nobody = (c["data"] for c in seen)
    assert admin == {"spiffe_id": "spiffe://x", "agent_did": "did:a", "reason": "admin_revocation", "revoked_by_developer_id": 4}
    assert system["revoked_by"] == "canary_revocation_drill_worker" and "revoked_by_developer_id" not in system
    assert "revoked_by" not in nobody and "revoked_by_developer_id" not in nobody


async def test_the_admin_actions_on_accounts_and_agents_name_ids_only(monkeypatch):
    from agentvault_registry.routers import admin_agents, admin_developers
    admin = SimpleNamespace(id=4, email="admin@example.org")
    for module in (admin_agents, admin_developers):
        emitter = Emitter()
        monkeypatch.setattr(module, "get_event_emitter", lambda e=emitter: e)
        if module is admin_agents:
            await module._emit_admin_action(event_type="AgentCredentialsRotated", agent_did="did:a", actor=admin, data={"x": 1})
        else:
            await module._emit_admin_action(event_type="DeveloperForceEmailVerify", target_developer_id=7, actor=admin, data={})
        assert len(emitter.received) == 1, "the act is announced once"
        (sent,) = emitter.received
        assert sent["data"]["actor_developer_id"] == 4 and _no_address(sent["data"]), sent["data"]
        assert "actor_email" not in sent["data"] and "target_email" not in sent["data"]


async def test_the_diagnostics_name_the_administrator_by_id(monkeypatch):
    from agentvault_registry.services.diagnostics import audit
    emitter = Emitter()
    monkeypatch.setattr(audit, "get_event_emitter", lambda: emitter)
    audit.emit_probe("eu", "c1", "ok", "fine", actor_developer_id=4)
    audit.emit_action("eu", "a1", "ok", True, "fine", actor_developer_id=4)
    audit.emit_probe("eu", "c2", "ok", "fine")
    assert len(emitter.received) == 3
    probe, action, anonymous = (c["data"] for c in emitter.received)
    assert probe["actor_developer_id"] == 4 and action["actor_developer_id"] == 4
    assert "actor" not in probe and "actor" not in action and "actor_developer_id" not in anonymous


async def test_the_quarantine_lift_names_the_administrator_by_id_and_a_lift_of_the_policy_names_nobody(monkeypatch):
    from agentvault_registry.services import federation_compliance_monitor as fcm

    class Row:
        federation_status = "quarantined"

    class Db:
        async def execute(self, _query):
            return SimpleNamespace(scalar_one_or_none=lambda: Row() if self.fresh else None)

        async def commit(self):
            pass

        fresh = True

    emitter = Emitter()
    monkeypatch.setattr(fcm, "get_event_emitter", lambda: emitter)
    monitor = fcm.FederationComplianceMonitor.__new__(fcm.FederationComplianceMonitor)
    for admin_id in (4, None):
        Row.federation_status = "quarantined"
        await monitor.lift_quarantine(Db(), 3, "abc", admin_email="admin@example.org", admin_id=admin_id)
    assert len(emitter.received) == 2
    named, nobody = (c["data"] for c in emitter.received)
    assert named == {"peer_registry_id": 3, "new_policy_hash": "abc", "lifted_by_developer_id": 4}
    assert nobody == {"peer_registry_id": 3, "new_policy_hash": "abc"}


# --- 3. the source ----------------------------------------------------------------------------------------------------------

PACKAGE = _event_texts.package()


def _functions(path, name):
    return [n for n in ast.walk(ast.parse(PACKAGE[path])) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]


def _keys(node):
    """The string keys of every dict literal and the names of every keyword in a piece of source."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Dict):
            out |= {k.value for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        if isinstance(n, ast.keyword) and n.arg:
            out.add(n.arg)
    return out


def test_the_address_group_of_the_scan_is_empty_and_no_address_is_named_in_an_event():
    from tests import test_event_words_v0687 as scan
    assert not [reason for reason in scan.MEANT if "address" in reason], "an event names an account by its id, never by an address"


@pytest.mark.parametrize("kind,field", sorted(act_words.ACTOR_FIELD.items()))
def test_each_event_that_names_who_acted_names_the_field_where_it_is_written(kind, field):
    homes = [p for p, src in PACKAGE.items() if f'"{kind}"' in src and not p.startswith("services/act_words")]
    assert homes, f"{kind} is written nowhere in the package"
    assert any(re.search(rf'["\b]{field}["\s=:]', PACKAGE[p]) for p in homes), \
        f"{kind} names no {field} in {homes}: the page would show nobody"


@pytest.mark.parametrize("path,function,gone", [
    ("routers/admin_agents.py", "_emit_admin_action", {"actor_email"}),
    ("routers/admin_developers.py", "_emit_admin_action", {"actor_email"}),
    ("routers/admin_developers.py", "force_password_reset", {"target_email"}),
    ("routers/admin_developers.py", "force_email_verify", {"target_email"}),
    ("routers/admin_developers.py", "revoke_api_keys", {"target_email"}),
    ("routers/admin_developers.py", "update_admin_flags", {"target_email"}),
    ("routers/agent_signing_keys_admin.py", "rotate_signing_key", {"rotated_by_email"}),
    ("routers/federation_disputes.py", "update_peer_slash_config", {"updated_by_email"}),
    ("routers/federation_admission.py", "complete_admission", {"admitted_by"}),
    ("routers/onboarding.py", "reset_agent_credentials", {"reset_by_email"}),
    ("routers/funding_requests.py", "approve_funding_request", {"approved_by"}),
    ("routers/agent_mtls.py", "admin_revoke_agent", {"revoked_by"}),
    ("services/organization_service.py", "create_invitation", {"email"}),
    ("services/federation_compliance_monitor.py", "lift_quarantine", {"lifted_by"}),
])
def test_the_events_no_longer_carry_the_address_field(path, function, gone):
    (fn,) = _functions(path, function)
    events = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and "emit" in ast.unparse(n.func)]
    assert events, f"{function} emits nothing"
    carried = set().union(*(_keys(c) for c in events))
    if path == "services/organization_service.py":                  # the invitation is stored with its address; the event is not
        carried = _keys(next(c for c in events if "OrganizationMemberInvited" in ast.unparse(c)))
    if path == "routers/federation_admission.py":
        carried = _keys(next(c for c in events if "RegistryFederated" in ast.unparse(c)))
    assert not (gone & carried), f"{function} still names {sorted(gone & carried)} in an event"


def test_the_admission_event_names_no_administrator_at_all():
    (fn,) = _functions("routers/federation_admission.py", "complete_admission")
    event = next(c for c in ast.walk(fn) if isinstance(c, ast.Call) and "RegistryFederated" in ast.unparse(c))
    assert not [k for k in _keys(event) if "admitted_by" in k or "admin" in k or "email" in k or k.endswith("_by")], _keys(event)


def test_the_fiat_settlement_event_carries_no_address_and_the_push_to_the_operator_keeps_it():
    (fn,) = _functions("routers/fiat_onramp.py", "_handle_routed_settle")
    assigned = {t.id: n.value for n in ast.walk(fn) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    assert "customer_email" not in _keys(assigned["settlement"])
    assert "customer_email" in _keys(assigned["callback_body"])
    event = next(c for c in ast.walk(fn) if isinstance(c, ast.Call) and "FiatRoutedSettlementInitiated" in ast.unparse(c))
    data = next(k.value for k in event.keywords if k.arg == "data")
    assert isinstance(data, ast.Name) and data.id == "settlement"
    push = next(c for c in ast.walk(fn) if isinstance(c, ast.Call) and ast.unparse(c.func).endswith("_post_operator_callback"))
    assert next(k.value for k in push.keywords if k.arg == "body").id == "callback_body"


def test_the_operators_own_purchase_row_holds_the_customers_address_for_the_event_fallback():
    """The fallback reads the address from the operator's own row first: the row is written with it at the operator's checkout."""
    src = PACKAGE["routers/fiat_onramp.py"]
    assert 'email=fp.customer_email or body.get("customer_email") or ""' in src
    assert src.count("customer_email=req.customer_email if is_anonymous else None") >= 1


def test_the_operator_rename_names_the_administrator_by_id():
    (fn,) = _functions("routers/cloud_operators.py", "reconcile_operator_identity")
    event = next(c for c in ast.walk(fn) if isinstance(c, ast.Call) and "OperatorRenamed" in ast.unparse(c))
    assert "actor_developer_id" in _keys(event)
    actor = next(v for d in ast.walk(event) if isinstance(d, ast.Dict) for k, v in zip(d.keys, d.values)
                 if isinstance(k, ast.Constant) and k.value == "actor")
    assert isinstance(actor, ast.Constant) and actor.value == "reconcile", "the actor is no longer built from the address"


# --- 4. a reader of an event of before V0688 -------------------------------------------------------------------------------

async def test_a_reader_of_an_older_event_is_given_the_address_it_carries_and_a_newer_one_has_it_filled_from_the_account():
    older = {"audit_id": None, "actor_email": "old-admin@example.org", "target_email": "dev@example.org", "target_developer_id": 7}
    data, own = await act_words.told(older, act="developer.suspended", about=7, actor_as="actor_email", target_as="target_email")
    assert own is True and data == older
    newer, own = await act_words.told({"target_developer_id": 7}, act="developer.suspended", about=7, actor_as="actor_email",
                                      target_as="target_email")
    assert own is True and "actor_email" not in newer, "an event with no row of the log names nobody to tell"


def test_the_reactors_that_read_an_address_of_an_act_ask_the_log_for_it():
    root = pathlib.Path(__file__).parent.parent / "src" / "agentvault_registry" / "background_tasks"
    for name, reads in (("reactor_developer_suspended.py", "target_email"), ("reactor_developer_reinstated.py", "target_email"),
                        ("reactor_agent_suspended.py", "actor_email"), ("reactor_agent_reinstated.py", "actor_email")):
        src = (root / name).read_text(encoding="utf-8")
        assert "act_words.told" in src and f'"{reads}"' in src, name
    assert asyncio.get_event_loop_policy() is not None
