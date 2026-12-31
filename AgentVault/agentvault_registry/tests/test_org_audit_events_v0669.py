"""V0669 T6 (order gwo_27b42348): services/org_audit.audited writes one organization event through the EXISTING _emit_org_event when a route returns, never on a refusal,
never a value, and never breaks the write it describes; the 23 event types the router now writes are the 23 of migration 0239's policy rows. The census (every write route
emits) is tests/test_org_audit_census_v0669.py; the migration's rows on a real Postgres are tests/test_org_audit_policies_v0669_db.py."""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import inspect
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROUTER = (ROOT / "src" / "agentvault_registry" / "routers" / "organizations.py").read_text(encoding="utf-8")


@pytest.fixture()
def sink(monkeypatch):
    got = []

    async def emit(event_type, aggregate_id, data, idempotency_key=None):
        got.append((event_type, aggregate_id, data))
    monkeypatch.setattr("agentvault_registry.services.organization_service._emit_org_event", emit)
    return got


def _run(coro):
    return asyncio.run(coro)


def test_a_route_that_returns_writes_one_event_under_the_organization_with_its_path_ids_and_the_actor(sink):
    from agentvault_registry.services.org_audit import audited, result_id

    @audited("OrganizationTeamCreated", extra=result_id("id"))
    async def route(actor, org_id, team_id=None):
        return {"id": 7, "name": "secret-looking-name"}
    _run(route(actor={"kind": "developer", "developer": type("D", (), {"id": 5})()}, org_id="org-1", team_id="t9"))
    ev, agg, data = sink[0]
    assert (ev, agg) == ("OrganizationTeamCreated", "org-1")
    assert data == {"organization_id": "org-1", "team_id": "t9", "by_kind": "developer", "by_developer_id": 5, "id": "7"}


def test_a_refusal_emits_nothing(sink):
    from fastapi import HTTPException
    from agentvault_registry.services.org_audit import audited

    @audited("OrganizationTeamDeleted")
    async def route(org_id):
        raise HTTPException(403, "no")
    with pytest.raises(HTTPException):
        _run(route(org_id="org-1"))
    assert sink == []


def test_a_settings_change_carries_the_key_names_never_the_values(sink):
    from agentvault_registry.services.org_audit import audited, names_of

    @audited("OrganizationSettingsChanged", extra=lambda kw, out: {"keys": names_of(kw.get("patch"))})
    async def route(org_id, patch):
        return {}
    _run(route(org_id="org-1", patch={"org_spend_ceiling_avt": 12345, "console_texts": {"k": "a private sentence"}}))
    data = sink[0][2]
    assert data["keys"] == ["console_texts", "org_spend_ceiling_avt"]
    assert "12345" not in str(data) and "a private sentence" not in str(data)


def test_body_field_names_are_written_never_their_values(sink):
    from pydantic import BaseModel
    from agentvault_registry.services.org_audit import audited, body_names

    class Upd(BaseModel):
        name: str | None = None
        description: str | None = None

    @audited("OrganizationUpdated", extra=body_names("org_update"))
    async def route(org_id, org_update):
        return {}
    _run(route(org_id="org-1", org_update=Upd(name="Quiet Name")))
    assert sink[0][2]["fields"] == ["name"] and "Quiet Name" not in str(sink[0][2])


def test_a_down_event_store_never_breaks_the_write(monkeypatch):
    from agentvault_registry.services.org_audit import audited

    async def boom(*a, **k):
        raise RuntimeError("event store down")
    monkeypatch.setattr("agentvault_registry.services.organization_service._emit_org_event", boom)

    @audited("OrganizationLogoRemoved")
    async def route(org_id):
        return {"ok": True}
    assert _run(route(org_id="org-1")) == {"ok": True}


def test_a_route_without_an_organization_id_writes_nothing(sink):
    from agentvault_registry.services.org_audit import audited

    @audited("OrganizationLogoRemoved")
    async def route():
        return 1
    assert _run(route()) == 1 and sink == []


def test_the_decorated_routes_keep_their_signatures_for_fastapi():
    from agentvault_registry.routers import organizations as O
    for name, params in (("update_organization_settings", {"actor", "org_id", "patch", "db"}), ("post_org_work_order", {"org_id"}),
                         ("assign_agent_to_org", {"org_id", "agent_did"})):
        got = set(inspect.signature(getattr(O, name)).parameters)
        assert params <= got, (name, got)


def test_the_event_types_the_router_writes_are_exactly_the_rows_of_migration_0239():
    types = re.findall(r'@audited\("(Organization\w+)"', ROUTER)
    spec = importlib.util.spec_from_file_location("m0239", ROOT / "alembic" / "versions" / "0239_org_audit_events.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # V0669 T9: the developer door's room naming reuses the type migration 0241 added for the agent door (OrganizationWorkOrderRoomNamed): 0239's 23 plus that one
    spec2 = importlib.util.spec_from_file_location("m0241", ROOT / "alembic" / "versions" / "0241_org_door_audit_events.py")
    mod2 = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(mod2)
    assert "OrganizationWorkOrderRoomNamed" in mod2.EMISSION_POLICY_ROWS
    # V0691 91-CH: changes asked and more time on an organization's order, their rows in migration 0349
    spec3 = importlib.util.spec_from_file_location("m0349", ROOT / "alembic" / "versions" / "0349_work_steps.py")
    mod3 = importlib.util.module_from_spec(spec3)
    spec3.loader.exec_module(mod3)
    # V0670 70-C2: the two per-entry procurement limit routes write the settings PUT's own type (the same act: a settings
    # change; the event's `keys` and `entry` name the entry), so that one type is written by three routes, every other by one
    again = ["OrganizationSettingsChanged"] * 2
    # V0691 91-BD: raise, extend, and the answer to a question (given and taken back) on an organization's open order, their rows
    # in migration 0352
    spec4 = importlib.util.spec_from_file_location("m0352", ROOT / "alembic" / "versions" / "0352_bid_change.py")
    mod4 = importlib.util.module_from_spec(spec4)
    spec4.loader.exec_module(mod4)
    # V0691 91-CH2: let go and a proposal on an organization's order, their rows in migration 0350; declining and taking back write one type
    spec5 = importlib.util.spec_from_file_location("m0350", ROOT / "alembic" / "versions" / "0350_work_ways.py")
    mod5 = importlib.util.module_from_spec(spec5)
    spec5.loader.exec_module(mod5)
    # pay after all is an accept and writes the accept's type
    again += ["OrganizationWorkOrderProposalEnded", "OrganizationWorkOrderVerified"]
    assert sorted(types) == sorted(list(mod._NEW_TYPES) + ["OrganizationWorkOrderRoomNamed"] + list(mod3.EMISSION_POLICY_ROWS)
                                   + list(mod5.EMISSION_POLICY_ROWS)
                                   + [t for t in mod4.EMISSION_POLICY_ROWS if t.startswith("Organization")] + again)
    assert len(set(types)) == 34 and types.count("OrganizationSettingsChanged") == 3
    assert mod.revision == "0239_org_audit_events" and mod.down_revision == "0238_distribution_releases" and len(mod.revision) <= 32


def test_no_new_type_collides_with_an_event_the_service_or_the_treasury_already_writes():
    existing = set(re.findall(r'_emit_org_event\(\s*"(Organization\w+)"', (ROOT / "src/agentvault_registry/services/organization_service.py").read_text()))
    existing |= set(re.findall(r'"(Organization\w+)"', (ROOT / "src/agentvault_registry/services/org_treasury.py").read_text()))
    types = set(re.findall(r'@audited\("(Organization\w+)"', ROUTER))
    assert not (types & existing), sorted(types & existing)


def test_every_event_type_the_router_writes_has_its_words_in_the_consoles_audit_tab():
    ts = (ROOT / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "services" / "orgAuditEvents.ts").read_text(encoding="utf-8")
    missing = [t for t in re.findall(r'@audited\("(Organization\w+)"', ROUTER) if f"{t}:" not in ts]
    assert not missing, missing
