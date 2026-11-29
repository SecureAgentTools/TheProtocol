"""V0677 77-WF4 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): GET /api/v1/workflows?organization_id= lists an organization's runs.

The answer names the organization it listed (`organization_id`), and the acting agent's own list names none (null): a reader (the console's RUNS
tab) shows a list as the organization's only when the answer says so, because a registry that does not know the filter answers the agent's own
workflows with a 200 (FastAPI drops a query parameter a route does not declare). The organization's list is read by whom a run is read by.
"""
from __future__ import annotations

import asyncio
import types

from agentvault_registry.routers import workflows as wr


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_the_organizations_list_names_it_and_asks_who_reads_it_and_the_own_list_names_none(monkeypatch):
    calls = []

    async def _reader(db, org_id, agent):
        calls.append(("reader", org_id, agent.did))

    async def _org(db, org_id, limit):
        calls.append(("org", org_id, limit))
        return [{"id": "wf_1"}]

    async def _own(db, did, limit):
        calls.append(("own", did, limit))
        return [{"id": "wf_mine"}]
    monkeypatch.setattr(wr, "guild_enabled", lambda: True)
    monkeypatch.setattr(wr.svc, "require_org_reader", _reader)
    monkeypatch.setattr(wr.svc, "list_for_org", _org)
    monkeypatch.setattr(wr.svc, "list_for", _own)
    agent = types.SimpleNamespace(did="did:theprotocol:eu.test:a")
    assert run(wr.my_workflows(limit=7, organization_id="org_1", agent=agent, db=None)) == {"workflows": [{"id": "wf_1"}], "organization_id": "org_1"}
    assert calls == [("reader", "org_1", agent.did), ("org", "org_1", 7)]          # who may read is asked before anything is listed
    calls.clear()
    assert run(wr.my_workflows(limit=5, organization_id=None, agent=agent, db=None)) == {"workflows": [{"id": "wf_mine"}], "organization_id": None}
    assert calls == [("own", agent.did, 5)]


def test_the_filter_is_a_declared_parameter_of_the_route():
    route = next(r for r in wr.router.routes if r.path == "/api/v1/workflows" and "GET" in r.methods)
    assert "organization_id" in {p.name for p in route.dependant.query_params}
