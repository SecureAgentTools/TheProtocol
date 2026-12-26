"""V0688 G1: GET /api/v1/agents/locations/treaty-networks, the networks this registry holds an ACTIVE treaty with, as the globe draws them.

What is pinned:
- only an active treaty is listed (a draining or a severed one, none at all, and a partner certificate that is not active, are not), and a
  registry only while its peer row is active and typed partner and its card names a position;
- the answer carries what the globe draws and nothing else: no peer address, no licence verdict, no hash, nothing a card carries beside
  its position, state and marks;
- the card address is an https address with a public host, or none;
- the route is public (no login), limited like the other public reads, and answers from a copy kept for a minute; a read that fails is
  an empty list, never an error.
Every test here is red on a tree without services/treaty_networks.py and the route.
"""
from __future__ import annotations

import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.middleware.rate_limiter import shared_limiter
from agentvault_registry.routers import agent_locations
from agentvault_registry.services import treaty_networks as tn

ROOT = "nt-partner.example.net"
OTHER = "other-partner.example.net"


def card(lat=50.48, lng=12.37, **extra):
    c = {
        "identity": {"registry_name": "partner-a", "display_name": "Partner A", "trust_domain": f"a.{ROOT}",
                     "public_url": "https://a.partner.example.net", "environment": "sandbox",
                     "federation_base_url": "https://a.partner.example.net:8443", "spiffe_id": f"spiffe://a.{ROOT}/registry/partner-a"},
        "operator": {"latitude": lat, "longitude": lng, "display_name": "an operator", "support_contact": "ops@example.net"},
        "lifecycle": {"status": "active", "internal_note": "never drawn"},
        "visual": {"orb_color": "#00d2d2", "orb_glow_color": "#00ffff", "icon_url": "/static/icon.png", "flare_encirclement_variant": "inferno",
                   "flare_encirclement_overlay": "panic-a", "sovereign_variant": None, "private_hint": "never drawn"},
    }
    c.update(extra)
    return c


def row(name="partner-a", status="ACTIVE", licence="partner", cached=None, td=f"a.{ROOT}"):
    return types.SimpleNamespace(name=name, status=status, licence_state=licence, trust_domain=td,
                                 base_url="https://a.partner.example.net:8443", cached_registry_card=cached if cached is not None else card())


def ctx(td=ROOT, treaty="active", state="active"):
    return types.SimpleNamespace(trust_domain=td, treaty=treaty, state=state)


def listed(roots, rows_of, names=None):
    return tn.draw_list(roots, rows_of, names or {ROOT: "Partner Network"})


# ── which treaties and which registries are drawn ──────────────────────────────

def test_an_active_treaty_is_drawn_with_the_roots_public_name_and_its_registries():
    out = listed([ctx()], {ROOT: [row()]})
    assert len(out) == 1
    net = out[0]
    assert (net["name"], net["trust_domain"], net["treaty"]) == ("Partner Network", ROOT, "active")
    assert len(net["registries"]) == 1
    one = net["registries"][0]
    assert (one["name"], one["display_name"], one["lat"], one["lng"], one["status"]) == ("partner-a", "Partner A", 50.48, 12.37, "active")
    assert one["visual"]["orb_color"] == "#00d2d2" and one["visual"]["flare_encirclement_variant"] == "inferno"
    assert one["card_url"] == "https://a.partner.example.net/.well-known/registry-card.json"


@pytest.mark.parametrize("treaty", ["draining", "severed", None])
def test_a_treaty_that_is_not_active_is_not_drawn(treaty):
    assert listed([ctx(treaty=treaty)], {ROOT: [row()]}) == []


@pytest.mark.parametrize("state", ["suspended", "revoked", "superseded", None])
def test_a_partner_certificate_that_is_not_active_on_the_list_draws_nothing(state):
    assert listed([ctx(state=state)], {ROOT: [row()]}) == []


def test_a_severed_treaty_disappears_while_an_active_one_stays():
    out = listed([ctx(), ctx(td=OTHER, treaty="severed")], {ROOT: [row()], OTHER: [row(name="b", td=f"b.{OTHER}")]})
    assert [n["trust_domain"] for n in out] == [ROOT]


@pytest.mark.parametrize("bad", [row(status="INACTIVE"), row(licence="revoked"), row(licence="draining"),
                                 row(cached=card(lat=None, lng=None)), row(cached=card(lat=0, lng=0)), row(cached=card(lat=91, lng=10)),
                                 row(cached=card(lat="x", lng=1)), row(cached={}), row(name="", cached=card(identity={"public_url": "https://x.example.net"}))])
def test_a_registry_is_drawn_only_when_active_partner_and_its_card_names_a_position(bad):
    good = row(name="partner-b", td=f"b.{ROOT}")
    out = listed([ctx()], {ROOT: [bad, good]})
    assert [r["name"] for r in out[0]["registries"]] == ["partner-b"]


def test_a_network_none_of_whose_registries_can_be_placed_is_not_listed():
    assert listed([ctx()], {ROOT: [row(cached=card(lat=None, lng=None))]}) == []


def test_the_name_falls_back_to_the_trust_domain_and_the_order_is_fixed():
    out = tn.draw_list([ctx(td=OTHER), ctx()], {ROOT: [row(name="z", td="z"), row(name="a", td="a")], OTHER: [row(name="o", td="o")]}, {})
    assert [n["name"] for n in out] == [ROOT, OTHER]
    assert [r["name"] for r in out[0]["registries"]] == ["a", "z"]


# ── nothing but what is drawn ──────────────────────────────────────────────────

def test_the_answer_carries_no_address_verdict_or_card_internals():
    out = listed([ctx()], {ROOT: [row()]})
    text = json.dumps(out)
    for secret in ("8443", "spiffe", "federation_base_url", "internal_note", "private_hint", "support_contact", "ops@example.net", "sandbox",
                   "licence", "hash"):
        assert secret not in text, secret
    assert set(out[0]) == {"name", "trust_domain", "treaty", "registries"}
    assert set(out[0]["registries"][0]) == {"name", "display_name", "trust_domain", "lat", "lng", "status", "visual", "card_url"}
    assert set(out[0]["registries"][0]["visual"]) <= set(tn.VISUAL_KEYS)


@pytest.mark.parametrize("public,expected", [
    ("https://a.partner.example.net", "https://a.partner.example.net/.well-known/registry-card.json"),
    ("https://a.partner.example.net/", "https://a.partner.example.net/.well-known/registry-card.json"),
    ("https://A.Partner.Example.Net:8443", "https://a.partner.example.net:8443/.well-known/registry-card.json"),
    ("http://a.partner.example.net", None),
    ("https://localhost", None),
    ("https://registry-a", None),
    ("https://10.0.0.5", None),
    ("https://reg.internal", None),
    ("https://user:pw@a.partner.example.net", None),
    ("ftp://a.partner.example.net", None),
    ("", None),
    (None, None),
])
def test_the_card_address_is_an_https_address_with_a_public_host_or_none(public, expected):
    assert tn.card_url_of({"identity": {"public_url": public}}) == expected


def test_no_card_address_when_the_card_has_no_identity():
    assert tn.card_url_of({}) is None and tn.card_url_of(None) is None


# ── the copy and the failure case ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_read_is_kept_for_a_minute_and_a_failed_read_is_an_empty_list(monkeypatch, caplog):
    tn.forget()
    calls = []

    async def fake_read(db):
        calls.append(1)
        return [{"name": "n"}]
    monkeypatch.setattr(tn, "_read", fake_read)
    assert await tn.treaty_networks(None) == [{"name": "n"}]
    assert await tn.treaty_networks(None) == [{"name": "n"}]
    assert len(calls) == 1
    tn.forget()

    async def broken(db):
        raise RuntimeError("the partner list is unreadable: https://secret.example.net:8443")
    monkeypatch.setattr(tn, "_read", broken)
    with caplog.at_level("WARNING"):
        assert await tn.treaty_networks(None) == []
    assert "secret.example.net" not in caplog.text and "RuntimeError" in caplog.text
    tn.forget()


# ── the route ──────────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.state.limiter = shared_limiter
    app.include_router(agent_locations.router, prefix="/api/v1/agents/locations")

    async def _get_db():
        yield None
    app.dependency_overrides[agent_locations.database.get_db] = _get_db
    tn.forget()

    async def fake(db):
        return [{"name": "Partner Network", "trust_domain": ROOT, "treaty": "active", "registries": []}]
    monkeypatch.setattr(tn, "treaty_networks", fake)
    yield TestClient(app)
    tn.forget()


def test_the_route_is_public_and_answers_the_list(client):
    r = client.get("/api/v1/agents/locations/treaty-networks")          # no login of any kind
    assert r.status_code == 200, r.text
    assert r.json() == {"networks": [{"name": "Partner Network", "trust_domain": ROOT, "treaty": "active", "registries": []}]}
    assert "no-store" in r.headers.get("cache-control", "")


def test_the_route_carries_its_own_limit_on_the_shared_limiter():
    key = f"{agent_locations.get_treaty_networks.__module__}.{agent_locations.get_treaty_networks.__name__}"
    limits = shared_limiter._route_limits.get(key)
    assert limits, f"no limit is declared on {key}"
    assert any("60" in str(getattr(l, "limit", l)) and "minute" in str(getattr(l, "limit", l)) for l in limits)
