"""V0688 87-FU: the federation tester's invitation names the right network's bundle address.

An invitation carries the SENDER's bundle address and the receiving network dials it. The tester sent a network its own address, which a
registry whose way out runs over the same bridge as its own published port cannot dial: the one row failed there. Now a registry with an
active peer asks that peer's address, read from the peer's own card; its own only when it has no active peer, or none whose card can be
read; and the row says which one was asked. BASE (f7c4f65a0): always the registry's own.
"""
from __future__ import annotations

from typing import Any, Dict

from agentvault_registry.api_tests.contracts import earned_ad_federation as F
from tests.test_tester_reds_v0679 import Bag, parse, peers, run

OWN = "https://own.example:8443/bundle"
THEIRS = "https://peer-b.example:8443/bundle"


def cards(by_url: Dict[str, Any]):
    asked = []

    async def card_of(base_url: str):
        asked.append(base_url)
        return by_url.get(base_url)
    card_of.asked = asked
    return card_of


def card(endpoint: str) -> Dict[str, Any]:
    return {"identity": {"trust_domain": "x"}, "federation": {"spire_bundle_endpoint": endpoint}}


def test_an_active_peer_is_asked_for_its_address_from_its_own_card():
    bag = Bag(peers(3, **{"2": {"status": "ACTIVE", "base_url": "https://peer-b.example", "peer_type": "frame", "name": "Peer B"}}))
    got, which = run(F._bundle_address(bag, parse, OWN, cards({"https://peer-b.example": card(THEIRS)})))
    assert got == THEIRS
    assert "active peer Peer B" in which and "its card" in which


def test_a_frame_peer_is_asked_before_another_kind_of_peer():
    bag = Bag(peers(3, **{"1": {"status": "ACTIVE", "base_url": "https://reg-a.example", "peer_type": "registry", "name": "A"},
                          "3": {"status": "ACTIVE", "base_url": "https://frame-c.example", "peer_type": "frame", "name": "C"}}))
    c = cards({"https://reg-a.example": card("https://a.example/bundle"), "https://frame-c.example": card(THEIRS)})
    got, _ = run(F._bundle_address(bag, parse, OWN, c))
    assert got == THEIRS and c.asked == ["https://frame-c.example"]


def test_no_active_peer_asks_its_own_and_says_so():
    bag = Bag(peers(3))
    got, which = run(F._bundle_address(bag, parse, OWN, cards({})))
    assert got == OWN and "it has no active peer" in which


def test_a_fixture_peer_on_the_reserved_host_is_never_asked():
    bag = Bag(peers(2, **{"1": {"status": "ACTIVE"}, "2": {"status": "ACTIVE"}}))
    c = cards({})
    got, which = run(F._bundle_address(bag, parse, OWN, c))
    assert got == OWN and c.asked == [] and "no active peer" in which


def test_peers_whose_card_cannot_be_read_leave_it_with_its_own_and_say_how_many():
    bag = Bag(peers(3, **{"1": {"status": "ACTIVE", "base_url": "https://p1.example"}, "2": {"status": "ACTIVE", "base_url": "https://p2.example"}}))
    got, which = run(F._bundle_address(bag, parse, OWN, cards({"https://p1.example": {"unrelated": 1}})))
    assert got == OWN and "none of its 2 active peers" in which


def test_a_peer_card_naming_no_https_address_is_not_used():
    bag = Bag(peers(2, **{"1": {"status": "ACTIVE", "base_url": "https://p1.example"}}))
    got, _ = run(F._bundle_address(bag, parse, OWN, cards({"https://p1.example": card("http://insecure.example/bundle")})))
    assert got == OWN


def test_the_invitation_names_that_address_and_its_row_says_which_one_was_asked(monkeypatch):
    sent: Dict[str, Any] = {}

    async def rpc(tool, args, jwt=None, timeout=20):
        return True, {"card": {"spire_bundle_endpoint": OWN}}, "200"

    async def step(rpc_, parse_, tool, tier, args, jwt, outcomes, **kw):
        sent.update(args)
        outcomes[tool] = {"args_used": {}}
        return False, {}
    monkeypatch.setattr(F, "step", step)
    monkeypatch.setattr(F, "effect_unmeasured", lambda o, t, why: None)

    async def theirs(bag_, parse_, own, card_of=None):
        return THEIRS, "the active peer B's, read from its card"
    monkeypatch.setattr(F, "_bundle_address", theirs)

    class Bag2:
        developer_jwt = "j"
    outcomes: Dict[str, dict] = {}
    run(F._invitation(rpc, lambda b: b.get("card", b), Bag2(), outcomes, {}))
    assert sent["bundle_endpoint_url"] == THEIRS, "the invitation names the peer's address, not the registry's own"
    assert outcomes["theprotocol_createFrameInvitation"]["args_used"]["bundle_address_asked"].startswith("the active peer B's")
