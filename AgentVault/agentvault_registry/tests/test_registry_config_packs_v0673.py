"""V0673 73-P8: the public registry-config states the compliance packs' frame switch, so the console shows an organization's Compliance tab only where packs can
act (shadow or enforce) and offers nothing where the frame says off. The same function the rails read (services/compliance_packs.frame_mode; unknown values
read as off). RED before: registry-config named no such field.
"""
from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [("off", "off"), ("", "off"), ("on", "off"), ("true", "off"), ("shadow", "shadow"), ("ENFORCE", "enforce")])
def test_registry_config_states_the_packs_frame_switch(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", value)
    assert registry_config()["compliance_packs_mode"] == want
    from agentvault_registry.services import compliance_packs as cp
    assert cp.frame_mode() == want                                      # the function the rails read


def test_unset_is_off(registry_config, monkeypatch):
    monkeypatch.delenv("COMPLIANCE_PACKS_MODE", raising=False)
    assert registry_config()["compliance_packs_mode"] == "off"
