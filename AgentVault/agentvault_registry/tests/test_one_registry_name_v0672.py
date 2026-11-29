"""V0672 72-OP3 (order gwo_638e07c16d3571d6d28518e6): one name per registry, the signed card's.

Measured on production's four cloud operators (2026-11-22, public reads): each one's registry-config named its own icon at
`/static/registry-cards/<td>_registry_cloud-op-<slug>/icon.png`, which answers 404, beside a card whose icon at
`..._registry_<slug>/icon.png` answers 200; each listed itself as its own peer (a `discovered` row under its own name); and its
`registry_name` was its container label `cloud-op-<slug>`. The label comes from REGISTRY_NAME (the provisioner's container
name); the icon address is the one the card row froze at upload, when the asset slug was derived from that label.

Pure tests here (the operator's and EU's environments set with monkeypatch); the row pass on a real Postgres is in
test_one_registry_name_v0672_db.py. RED before: the icon test and the self-row rule.
"""
from __future__ import annotations

import pytest

OPERATOR = {"REGISTRY_NAME": "cloud-op-shenzhen", "REGISTRY_FEDERATION_NAME": "shenzhen", "SPIRE_TRUST_DOMAIN": "asia.theprotocol.cloud",
            "PUBLIC_URL": "https://shenzhen.op.theprotocol.cloud:8443", "MINTING_AUTHORITY": "disabled"}
EU = {"REGISTRY_NAME": "EU", "SPIRE_TRUST_DOMAIN": "eu.theprotocol.cloud", "PUBLIC_URL": "https://eu.theprotocol.cloud",
      "BILATERAL_PEER_NAME": "EU"}
FROZEN = "/static/registry-cards/asia.theprotocol.cloud_registry_cloud-op-shenzhen/icon.png"


def _env(monkeypatch, env):
    for k in ("REGISTRY_NAME", "REGISTRY_FEDERATION_NAME", "SPIRE_TRUST_DOMAIN", "PUBLIC_URL", "MINTING_AUTHORITY", "BILATERAL_PEER_NAME",
              "REGISTRY_PUBLIC_URL", "BASE_URL", "FEDERATION_BASE_URL", "REGISTRY_DISPLAY_NAME", "MAINFRAME_PUBLIC_URL_SELF"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "REGISTRY_NAME", env["REGISTRY_NAME"], raising=False)


def test_an_operators_config_names_the_icon_its_card_serves(monkeypatch):
    _env(monkeypatch, OPERATOR)
    from agentvault_registry.core import federation_view as fv
    from agentvault_registry.services.registry_card_builder import normalize_card_asset_url
    me = fv.self_entry(fv._self_display_card({"visual": {"icon_url": FROZEN, "theme": "sovereign"}}))
    card_icon = normalize_card_asset_url(FROZEN)                       # what the card builder serves
    assert card_icon == "/static/registry-cards/asia.theprotocol.cloud_registry_shenzhen/icon.png"
    assert me["icon_url"] == "https://shenzhen.op.theprotocol.cloud" + card_icon
    assert (me["name"], me["key"]) == ("shenzhen", "shenzhen")


def test_control_eus_config_is_unchanged(monkeypatch):
    _env(monkeypatch, EU)
    from agentvault_registry.core import federation_view as fv
    icon = "/static/registry-cards/eu.theprotocol.cloud_registry_EU/icon.png"
    me = fv.self_entry(fv._self_display_card({"visual": {"icon_url": icon}, "display_name": "EU"}))
    assert me["icon_url"] == "https://eu.theprotocol.cloud" + icon
    assert (me["name"], me["display_name"]) == ("EU", "EU")
    # an absolute or foreign address is never rewritten
    me = fv.self_entry(fv._self_display_card({"visual": {"icon_url": "https://cdn.example/logo.png"}}))
    assert me["icon_url"] == "https://cdn.example/logo.png"


@pytest.mark.parametrize("name,base,want", [
    ("shenzhen", "https://shenzhen.op.theprotocol.cloud:8443", True),         # the row each operator held for itself
    ("cloud-op-shenzhen", "", True),                                          # its container label
    ("SHENZHEN", "", True),
    ("Shenzhen", "https://elsewhere.example:8443", False),                  # our display name with a foreign host: a peer
    ("shenzhen", "https://other.op.example:8443", False),                   # our federation name, a foreign host: a peer
    ("somename", "https://shenzhen.op.theprotocol.cloud:8443", True),         # another spelling, its own address
    ("ASIA", "https://asia.theprotocol.cloud:8443", False),                   # its parent
    ("hochiminh", "https://hochiminh.op.theprotocol.cloud:8443", False),      # a sibling operator
    ("", "", False),
])
def test_an_operator_recognises_a_row_that_names_itself(monkeypatch, name, base, want):
    _env(monkeypatch, OPERATOR)
    from agentvault_registry.services.peer_self_rows import is_self
    from types import SimpleNamespace
    assert is_self(SimpleNamespace(name=name, base_url=base)) is want


def test_control_eu_keeps_every_peer(monkeypatch):
    _env(monkeypatch, EU)
    from agentvault_registry.services.peer_self_rows import is_self
    from types import SimpleNamespace
    assert is_self(SimpleNamespace(name="EU", base_url="https://eu.theprotocol.cloud:8443")) is True
    for name, base in (("ASIA", "https://asia.theprotocol.cloud:8443"), ("amsterdam", "https://amsterdam.op.theprotocol.cloud:8443"),
                       ("lisbon", "https://lisbon.op.theprotocol.cloud:8443")):
        assert is_self(SimpleNamespace(name=name, base_url=base)) is False, name


def test_a_bilateral_peer_name_never_makes_the_peer_self(monkeypatch):
    """session-lead's guard: BILATERAL_PEER_NAME is EU's own name on EU today, but a deployment that set it to its PEER's name must not
    have the self pass deactivate that peer. The variable is not one of this rule's names; EU's own row is still self by its name."""
    from agentvault_registry.services.peer_self_rows import is_self
    from types import SimpleNamespace
    _env(monkeypatch, {**EU, "BILATERAL_PEER_NAME": "ASIA"})
    assert is_self(SimpleNamespace(name="ASIA", base_url="https://asia.theprotocol.cloud:8443")) is False
    assert is_self(SimpleNamespace(name="EU", base_url="")) is True


def test_a_row_named_like_us_at_a_foreign_host_stays_a_peer(monkeypatch):
    """session-lead's guard: a row with an address is self only by that address. Named like our display name ("Shenzhen", which
    REGISTRY_DISPLAY_NAME carries on an operator) at a foreign host, it stays; the ghost each operator held is still self by host."""
    from agentvault_registry.services.peer_self_rows import is_self
    from types import SimpleNamespace
    _env(monkeypatch, {**OPERATOR, "REGISTRY_DISPLAY_NAME": "Shenzhen"})
    assert is_self(SimpleNamespace(name="Shenzhen", base_url="https://another-shenzhen.example:8443")) is False
    assert is_self(SimpleNamespace(name="Shenzhen", base_url="")) is True              # no address: judged by name
    assert is_self(SimpleNamespace(name="shenzhen", base_url="https://shenzhen.op.theprotocol.cloud:8443")) is True
