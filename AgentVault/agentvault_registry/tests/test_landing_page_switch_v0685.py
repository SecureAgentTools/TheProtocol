"""V0685 85-LB1: the frame's landing page switch. The public registry-config states `landing_page` (LANDING_PAGE: classic or
story, any case, trimmed; any other word or none reads classic), the root route of the console picks its view by it, and the
switch manifest declares it with the same values and default as the code that reads it.
RED on 43a92ea8f: no core/landing_page, no landing_page in registry-config, no LANDING_PAGE in the manifest.
"""
from __future__ import annotations

import asyncio
import json
import pathlib

import pytest

MANIFEST = pathlib.Path(__file__).resolve().parents[1] / "config" / "switches.json"


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [
    ("story", "story"), ("STORY", "story"), (" Story \n", "story"),
    ("classic", "classic"), ("Classic", "classic"),
    ("", "classic"), ("   ", "classic"), ("new", "classic"), ("stories", "classic"), ("story-v2", "classic"), ("true", "classic"),
])
def test_the_switch_reads_story_or_classic_and_nothing_else(monkeypatch, value, want):
    from agentvault_registry.core import landing_page as lp
    monkeypatch.setenv("LANDING_PAGE", value)
    assert lp.landing_page() == want
    assert lp.landing_page({"LANDING_PAGE": value}) == want          # a given env reads the same way


def test_unset_reads_classic(monkeypatch):
    from agentvault_registry.core import landing_page as lp
    monkeypatch.delenv("LANDING_PAGE", raising=False)
    assert lp.landing_page() == "classic"
    assert lp.landing_page({}) == "classic"


def test_a_given_env_is_read_instead_of_the_process_env(monkeypatch):
    from agentvault_registry.core import landing_page as lp
    monkeypatch.setenv("LANDING_PAGE", "story")
    assert lp.landing_page({}) == "classic"
    assert lp.landing_page({"LANDING_PAGE": "classic"}) == "classic"
    monkeypatch.setenv("LANDING_PAGE", "classic")
    assert lp.landing_page({"LANDING_PAGE": "story"}) == "story"


@pytest.mark.parametrize("value,want", [("story", "story"), ("STORY ", "story"), ("classic", "classic"), ("other", "classic")])
def test_registry_config_states_the_landing_page(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("LANDING_PAGE", value)
    assert registry_config()["landing_page"] == want


def test_registry_config_without_the_env_states_classic(registry_config, monkeypatch):
    monkeypatch.delenv("LANDING_PAGE", raising=False)
    assert registry_config()["landing_page"] == "classic"


def test_registry_config_reads_the_env_at_each_call(registry_config, monkeypatch):
    monkeypatch.setenv("LANDING_PAGE", "story")
    assert registry_config()["landing_page"] == "story"
    monkeypatch.setenv("LANDING_PAGE", "classic")
    assert registry_config()["landing_page"] == "classic"


def test_the_manifest_declares_the_switch_as_the_code_reads_it():
    from agentvault_registry.core import landing_page as lp
    from agentvault_registry.services import switch_manifest as sm
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert sm.validate(m) == []
    entries = [e for e in m["switches"] if e["name"] == "LANDING_PAGE"]
    assert len(entries) == 1
    e = entries[0]
    assert e["component"] == "registry" and e["type"] == "mode"
    assert tuple(e["values"]) == lp.CHOICES == ("classic", "story")
    assert e["default"] == lp.CLASSIC and e["other"] == lp.CLASSIC
    assert not e.get("backfilled")
