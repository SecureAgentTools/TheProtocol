"""V0677 77-RT, the behavioural control: a target whose host name LOOKS like a sandbox ('sbx-alpha') is not thereby one.

The cut's /run started a sweep on any API_TEST_TARGET_URL whose host name matched a hint ('sbx-alpha', ':8150', 'sandbox-a', ...). Now the
target's card is read and its licence must verify to a test genesis this console names; a target whose card cannot be read (here: no such
host) or that proves nothing is refused with the reason, and no sweep starts. Imports nothing 77-RT added, so it runs on the cut.
RED on the cut: 200, the sweep started on the host name alone.
"""
from __future__ import annotations

import types

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import security
from agentvault_registry.core import federation_view
from agentvault_registry.routers import mcp_tester as mt


def test_a_sandbox_looking_host_name_starts_nothing(monkeypatch):
    started = []

    async def _sweep(*a, **k):
        started.append(a)

    async def _nothing(*a, **k):
        return None

    async def _no_runs(limit=0):
        return []
    monkeypatch.setenv("API_TEST_EXECUTION_ENABLED", "true")     # V0691 91-ET: runs start only where this switch is on
    monkeypatch.delenv("FRAME_POSTURE", raising=False)
    monkeypatch.setattr(mt, "API_TEST_TARGET_URL", "http://sbx-alpha-registry.invalid:8150")
    monkeypatch.setenv("MCP_TESTER_TEST_GENESIS", "sandbox-a.invalid")
    monkeypatch.setattr(mt, "_execute_sweep_background", _sweep)
    monkeypatch.setattr(mt, "_redis_or_die", _nothing)
    monkeypatch.setattr(mt, "_list_recent_run_ids", _no_runs)
    monkeypatch.setattr(mt, "_save_run_meta", _nothing)
    monkeypatch.setattr(federation_view, "manifest_now", _nothing, raising=False)
    monkeypatch.setattr(security, "admin_credential", lambda dev: True)
    app = FastAPI()
    app.include_router(mt.router)
    app.dependency_overrides[security.get_current_developer] = lambda: types.SimpleNamespace(id=7, is_admin=True)
    r = TestClient(app).post("/admin/mcp-tester/run", json={"flow_name": "flow_mcp_lifecycle_complete"}, headers={"Authorization": "Bearer x"})
    assert r.status_code == 409 and "target_does_not_fit" in r.text and "could not be read" in r.text, (r.status_code, r.text[:300])
    assert started == []
