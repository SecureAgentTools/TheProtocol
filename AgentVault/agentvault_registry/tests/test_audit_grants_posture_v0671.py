"""V0671 71-A2F (order gwo_6a0e62bd66eabdee89a78388; session-tester's finding, work room seq 607): the public registry-config states whether this
registry serves audit grants, so the console asks for the grants list only where they are served. With AUDIT_GRANTS_MODE off (production's posture)
every route of the rail answers 404, and the console's Settings asked for the list on every load anyway: one failing call per load, which the
console suite and the nightly count. RED before: registry-config named no such field.

The route is called for real (the app's own endpoint function), with the frame manifest's database read stood in.
"""
from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None                                                    # the manifest's database read: served as manifest_version 0
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [("off", False), ("", False), ("on", True), ("ON", True)])
def test_registry_config_states_whether_audit_grants_are_served(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", value)
    cfg = registry_config()
    assert cfg["audit_grants_enabled"] is want
    from agentvault_registry.services import audit_grants as ag
    assert ag.enabled() is want                                       # the same function the rail's 404 reads


def test_unset_is_off_like_the_rail(registry_config, monkeypatch):
    monkeypatch.delenv("AUDIT_GRANTS_MODE", raising=False)
    assert registry_config()["audit_grants_enabled"] is False
