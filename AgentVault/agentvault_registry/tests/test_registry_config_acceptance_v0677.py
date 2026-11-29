"""V0677 77-A1 follow-up (the batch plan's rule 4: every new switch is off unless set and published in the public configuration): the public
registry-config states GUILD_ACCEPTANCE_MODE, read from the same function the acceptance routes and the gate read (services/acceptance.mode;
an unknown word reads as off), so a console offers agreed tests only where they are served. RED before: registry-config named no such field.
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


@pytest.mark.parametrize("value,want", [("off", "off"), ("", "off"), ("enforce", "off"), ("true", "off"), ("SHADOW", "shadow"), ("on", "on")])
def test_registry_config_states_the_agreed_tests_switch(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", value)
    assert registry_config()["guild_acceptance_mode"] == want
    from agentvault_registry.services import acceptance as acc
    assert acc.mode() == want                                           # the function the routes and the gate read


def test_unset_is_off(registry_config, monkeypatch):
    monkeypatch.delenv("GUILD_ACCEPTANCE_MODE", raising=False)
    assert registry_config()["guild_acceptance_mode"] == "off"
