"""Batch B, the cut: C1 (an organization's agent door, routers/org_commission.py) beside T6 (the organization's audit trail at every door).

T6's census covers routers/organizations.py, the developer door. C1's door reached the cut beside it and wrote only the admin audit row
(log_admin_action), so an order an organization's agent posted, awarded, verified, cancelled, disputed or ended never showed on the
organization's audit tab. Its seven write routes now write the organization event through the same services/org_audit.audited, with the
agent that acted as the actor. RED before: all seven silent, the decorator blind to an agent, three types with no row, entry or words.
"""
from __future__ import annotations

import ast
import importlib.util
import pathlib
import re

import pytest
from fastapi import HTTPException

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "agentvault_registry"
DOOR = SRC / "routers" / "org_commission.py"
WORDS = SRC / "static" / "new_registry_frontend" / "src" / "services" / "orgAuditEvents.ts"
VERSIONS = ROOT / "alembic" / "versions"


def _census():
    spec = importlib.util.spec_from_file_location("org_audit_census_v0669", ROOT / "tests" / "test_org_audit_census_v0669.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_write_route_of_the_agent_door_writes_an_organization_event():
    census = _census()
    rows = census.write_routes(DOOR)
    assert len(rows) >= 7, rows                                       # a probe that saw nothing is no census
    em = census.emitters(SRC)
    silent = sorted(f"{m} {p} ({name})" for m, p, name, calls in rows if not (calls & em))
    assert not silent, f"{len(silent)} route(s) of the agent door write no organization event:\n  " + "\n  ".join(silent)


def test_the_event_names_the_agent_that_acted_and_the_developer_door_reads_as_before():
    from agentvault_registry.services import org_audit

    class Agent:
        did = "did:theprotocol:eu.example:aaaa"

    class Dev:
        id = 6

    assert org_audit._actor({"agent": Agent()}) == {"by_agent_did": "did:theprotocol:eu.example:aaaa"}
    assert org_audit._actor({"current_developer": Dev()}) == {"by_developer": 6}
    assert org_audit._actor({}) == {}


async def test_a_door_route_writes_one_event_after_it_returns_and_none_when_refused(monkeypatch):
    from agentvault_registry.services import org_audit, organization_service

    written = []

    async def _emit(event_type, org_id, data):
        written.append((event_type, org_id, data))

    monkeypatch.setattr(organization_service, "_emit_org_event", _emit)

    class Agent:
        did = "did:theprotocol:eu.example:bbbb"

    class Body:
        ending = "return"

    @org_audit.audited("OrganizationWorkOrderHeldPayoutEnded", extra=lambda kw, out: {"ending": getattr(kw.get("body"), "ending", None)})
    async def route(*, body, org_id, oid, agent, refuse=False):
        if refuse:
            raise HTTPException(409, "refused")
        return {"ok": True, "order_id": oid}

    await route(body=Body(), org_id="org-1", oid="gwo_1", agent=Agent())
    assert written == [("OrganizationWorkOrderHeldPayoutEnded", "org-1", {
        "organization_id": "org-1", "oid": "gwo_1", "by_agent_did": "did:theprotocol:eu.example:bbbb", "ending": "return"})]
    with pytest.raises(HTTPException):
        await route(body=Body(), org_id="org-1", oid="gwo_1", agent=Agent(), refuse=True)
    assert len(written) == 1                                          # a refusal writes nothing


def _policy_rows():
    out = {}
    for p in sorted(VERSIONS.glob("*.py")):
        for node in ast.parse(p.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "EMISSION_POLICY_ROWS" for t in node.targets):
                out.update(ast.literal_eval(node.value))
    return out


def test_every_type_the_door_writes_has_its_policy_row_its_catalog_entry_and_its_words():
    from agentvault_registry.core.event_catalog import REGISTRY_EMITS

    types = set(re.findall(r'@audited\("(Organization\w+)"', DOOR.read_text(encoding="utf-8")))
    assert {"OrganizationWorkOrderPosted", "OrganizationWorkOrderHeldPayoutEnded", "OrganizationWorkOrderPayoutDisputed"} <= types, types
    rows = _policy_rows()
    words = WORDS.read_text(encoding="utf-8")
    for t in sorted(types):
        assert rows.get(t) == (True, False, True), (t, rows.get(t))   # the registry writes it, the TEG never, no balance
        assert t in REGISTRY_EMITS, t
        assert f"{t}:" in words, t


def test_the_new_rows_migration_follows_t6s_and_c3s():
    spec = importlib.util.spec_from_file_location("m0241", VERSIONS / "0241_org_door_audit_events.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0241_org_door_audit_events" and mod.down_revision == "0240_chat_room_names_owner" and len(mod.revision) <= 32
    assert set(mod.EMISSION_POLICY_ROWS) == {"OrganizationWorkOrderRoomNamed", "OrganizationWorkOrderPayoutDisputed", "OrganizationWorkOrderHeldPayoutEnded"}
