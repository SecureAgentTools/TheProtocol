"""V0679 79-JS item 1: the registry publishes the catalogue of what can be regulated, once.

79-JP's console mirrors the server's vocabulary (services/registryCard/regulation.ts): the acts REGAUTH knows (REG_ACTIONS), the ones it
shows and never gates (DISPLAY_ONLY_ACTIONS), each act's default scope, and the domains a regulator's claim can name (DOMAINS) with the
ones a rail reads (ACTING_DOMAINS). A second copy drifts. Now /api/v1/public/registry-config carries `regulation_catalogue`, built from
those same constants, and the console reads it (its copy is the fallback for an older registry). RED before: the config had no such field.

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


def test_the_public_config_names_every_act_and_every_domain_from_the_constants_the_rails_read(registry_config):
    from agentvault_registry.services import regulator_role as rr
    from agentvault_registry.services import regulatory_auth as ra
    cat = registry_config()["regulation_catalogue"]
    assert [a["action"] for a in cat["actions"]] == list(ra.REG_ACTIONS)
    assert {a["action"] for a in cat["actions"] if a["display_only"]} == set(ra.DISPLAY_ONLY_ACTIONS)
    assert {a["action"]: a["default_scope"] for a in cat["actions"]} == {a: ra.declared_scope(a, {}) for a in ra.REG_ACTIONS}
    assert [d["domain"] for d in cat["domains"]] == list(rr.DOMAINS)
    assert {d["domain"] for d in cat["domains"] if d["acting"]} == set(rr.ACTING_DOMAINS)


def test_the_catalogue_follows_the_constants_it_is_built_from(registry_config, monkeypatch):
    """Built at the call from the module constants, never a copy: an act added to REGAUTH is in the catalogue the next call."""
    from agentvault_registry.services import regulator_role as rr
    from agentvault_registry.services import regulatory_auth as ra
    monkeypatch.setattr(ra, "REG_ACTIONS", ra.REG_ACTIONS + ("bridge.mint",))
    monkeypatch.setattr(rr, "ACTING_DOMAINS", ("financial", "data_protection"))
    cat = registry_config()["regulation_catalogue"]
    assert cat["actions"][-1] == {"action": "bridge.mint", "display_only": False, "default_scope": "registry"}
    assert {d["domain"]: d["acting"] for d in cat["domains"]} == {"financial": True, "data_protection": True, "ai_act": False}


def test_the_catalogue_is_plain_data_a_page_can_read():
    from agentvault_registry.services.regulatory_auth import regulation_catalogue
    cat = regulation_catalogue()
    assert set(cat) == {"actions", "domains"}
    # V0680 80-RC: an act that had another id lists it under `aliases` (tests/test_regulated_act_launch_v0680.py)
    assert all(set(a) - {"aliases"} == {"action", "display_only", "default_scope"} for a in cat["actions"])
    assert all(all(isinstance(x, str) for x in a["aliases"]) for a in cat["actions"] if "aliases" in a)
    assert all(set(d) == {"domain", "acting"} for d in cat["domains"])
    assert all(isinstance(a["display_only"], bool) for a in cat["actions"])
