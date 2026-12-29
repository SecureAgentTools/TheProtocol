"""90-MT (point 5): an invitation for a new network on a fresh pair.

Two networks of a fresh pair live on one host. The invitation names the peer's public bundle address, and the registry's
probe dials it from inside its container, which does not reach a published port on its own host: "Bundle endpoint probe
failed: Timed out connecting to https://nt261227x1b.theprotocol.cloud:9115/" (V0689's pair, 2026-12-27). The standup's
federate step names such a peer's SPIRE server by its container name (scripts/hetzner_demo/standup_federate.py
invitation_bundle_url), and the tester now asks that address once more when, and only when, the probe could not reach the
first one at all. Refused again, the first refusal stays the row's, with the second try written beside it.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_federation as F
from tests.test_tester_reds_v0679 import run

CREATE = "theprotocol_createFrameInvitation"
PUBLIC = "https://nt261227x1b.theprotocol.cloud:9115/"
INSIDE = "https://nt261227x1b-spire-server:8443/"
TIMED_OUT = f"Bundle endpoint probe failed: Timed out connecting to {PUBLIC}"


class World:
    """The registry as the invitation step meets it: each address answers what `answers` says (None = an invitation)."""

    def __init__(self, answers: Dict[str, Any]):
        self.answers, self.asked, self.rejected = answers, [], []

    async def rpc(self, tool, args, jwt=None, timeout=20):
        return True, {"card": {"spire_bundle_endpoint": "https://own.example:8443/"}}, "200"

    async def step(self, rpc_, parse_, tool, tier, args, jwt, outcomes, **kw):
        url = args["bundle_endpoint_url"]
        self.asked.append((url, args["initiator_nonce"], args["trust_domain"]))
        refusal = self.answers.get(url, "Bundle endpoint probe failed: HTTP 404 from " + url)
        if refusal is None:
            outcomes[tool] = {"tool_name": tool, "healthy": True, "status": "ok", "args_used": {}}
            return True, {"id": f"inv-{len(self.asked)}", "status": "pending"}
        outcomes[tool] = {"tool_name": tool, "healthy": False, "status": "fail", "args_used": {},
                          "fail_reason": f"step '{tool}' HTTP 422 ({url})"}
        return False, {"detail": refusal}

    async def effect(self, bag, parse, tool, args, outcomes, check=None):
        self.rejected.append(args["invitation_id"])
        return False, {}


@pytest.fixture
def world(monkeypatch):
    def make(answers: Dict[str, Any]) -> World:
        w = World(answers)
        monkeypatch.setattr(F, "step", w.step)
        monkeypatch.setattr(F, "effect", w.effect)
        monkeypatch.setattr(F, "effect_unmeasured", lambda o, t, why: o.setdefault(f"unmeasured:{t}", why))

        async def peer_address(bag_, parse_, own, card_of=None):
            return PUBLIC, "the active peer nt261227x1b's, read from its card"
        monkeypatch.setattr(F, "_bundle_address", peer_address)
        return w
    return make


class Bag:
    developer_jwt = "j"


def invite(w: World) -> Dict[str, dict]:
    outcomes: Dict[str, dict] = {}
    run(F._invitation(w.rpc, lambda b: b.get("card", b), Bag(), outcomes, {}))
    return outcomes


def test_a_public_address_that_times_out_from_inside_is_asked_again_by_its_container_name(world):
    w = world({PUBLIC: TIMED_OUT, INSIDE: None})
    out = invite(w)
    assert [a[0] for a in w.asked] == [PUBLIC, INSIDE]
    assert w.asked[0][1] != w.asked[1][1], "a fresh nonce for the second try"
    assert w.asked[0][2] == w.asked[1][2], "the same invitation, only the address differs"
    row = out[CREATE]
    assert row["healthy"] is True
    said = row["args_used"]["bundle_address_asked"]
    assert said.startswith("the active peer nt261227x1b's") and INSIDE in said and "Timed out connecting" in said
    assert w.rejected == ["inv-2"], "the invitation the second try made is the one rejected"


def test_refused_again_the_first_refusal_stays_the_rows_and_the_second_try_is_written_beside_it(world):
    w = world({PUBLIC: TIMED_OUT, INSIDE: f"Bundle endpoint probe failed: Connection failed: [Errno -2] Name or service not known"})
    out = invite(w)
    assert [a[0] for a in w.asked] == [PUBLIC, INSIDE]
    row = out[CREATE]
    assert row["healthy"] is False and row["fail_reason"] == f"step '{CREATE}' HTTP 422 ({PUBLIC})", "the first refusal's row"
    assert row["args_used"]["bundle_address_retry"].startswith(f"{INSIDE}, refused too: ")
    assert "Name or service not known" in row["args_used"]["bundle_address_retry"]
    assert "bundle_address_asked" in row["args_used"]
    assert w.rejected == [] and "unmeasured:theprotocol_rejectFrameInvitation" in out


@pytest.mark.parametrize("refusal", [
    f"Bundle endpoint probe failed: HTTP 404 from {PUBLIC}",
    "Bundle endpoint probe failed: the bundle endpoint must be a public https address that answers",
    "An earlier invitation for trust domain 'x' is still pending here",
])
def test_a_refusal_for_any_other_reason_is_not_asked_again(world, refusal):
    w = world({PUBLIC: refusal})
    out = invite(w)
    assert [a[0] for a in w.asked] == [PUBLIC]
    assert out[CREATE]["healthy"] is False and "bundle_address_retry" not in out[CREATE]["args_used"]


def test_an_address_that_answers_is_asked_once(world):
    w = world({PUBLIC: None})
    out = invite(w)
    assert [a[0] for a in w.asked] == [PUBLIC]
    assert out[CREATE]["args_used"]["bundle_address_asked"] == "the active peer nt261227x1b's, read from its card"


@pytest.mark.parametrize("url, inside", [
    (PUBLIC, INSIDE),
    ("https://NT261219X91A.theprotocol.cloud:9115/bundle", "https://nt261219x91a-spire-server:8443/"),
    ("https://sandbox-b.theprotocol.cloud/", "https://sandbox-b-spire-server:8443/"),
    ("https://10.0.0.7:8443/", None),
    ("https://[fd00::7]:8443/", None),
    ("https://spire:8443/", None),
    ("https://-bad.example/", None),
    ("not a url", None),
])
def test_the_container_address_of_a_bundle_host(url, inside):
    assert F._container_address(url) == inside
