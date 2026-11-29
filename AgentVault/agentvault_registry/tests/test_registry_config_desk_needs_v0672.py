"""V0672 72-OP1 (a pane the deployment cannot serve is missing on the whole desk): the desk leaves a pane out where this registry cannot serve what the pane reads, and it can only know that
if the public registry-config states it. Two rails the config did not name: the AGORA venue (EXCHANGE_ENABLED, read by services/exchange_service)
and the Guild (GUILD_ENABLED, read by routers/guild.guild_enabled). RED before: registry-config named neither field.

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
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [("true", True), ("TRUE", True), ("false", False), ("", False)])
def test_registry_config_states_whether_the_guild_is_served(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("GUILD_ENABLED", value)
    assert registry_config()["guild_enabled"] is want
    from agentvault_registry.routers.guild import guild_enabled
    assert guild_enabled() is want                                     # the same function the Guild's routes refuse on


def test_unset_guild_is_off_like_the_rail(registry_config, monkeypatch):
    monkeypatch.delenv("GUILD_ENABLED", raising=False)
    assert registry_config()["guild_enabled"] is False


@pytest.mark.parametrize("flag", [True, False])
def test_registry_config_states_whether_the_venue_is_served(registry_config, monkeypatch, flag):
    from agentvault_registry.services import exchange_service as xs
    monkeypatch.setattr(xs, "EXCHANGE_ENABLED", flag)                  # the constant the venue's rails read
    assert registry_config()["exchange_enabled"] is flag
