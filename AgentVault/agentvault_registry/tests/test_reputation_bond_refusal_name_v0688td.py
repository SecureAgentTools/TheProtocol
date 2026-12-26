"""V0688 88-TD part 4: the bond gate's refusal says which registry holds the bond, once, and only when the registry has a real name.

The sentence keeps every phrase it had (nine test files pin parts of it). `registry_display_name()` ends in the placeholder
"registry" when nothing names the frame; that is not a name and is never printed as one.
"""
from decimal import Decimal

import pytest

from agentvault_registry.services import reputation_bond as rb

DID = "did:theprotocol:partner.example.net:23d12938-facf-4ff2-bde1-df1d2dff0e20"
OLD = (f"{DID} holds no reputation bond. Providing services here (contract_accept) requires a bond of 250 {{ccy}} held in escrow by this "
       f"registry. Deposit it from the agent's own balance (POST /api/v1/agents/reputation-bond/deposit) or fund it from your wallet agent "
       f"(POST /api/v1/developers/me/agents/{DID}/reputation-bond).")


def _old(monkeypatch) -> str:
    monkeypatch.setattr(rb, "frame_currency", lambda: "PTN")
    return OLD.format(ccy="PTN")


def test_a_real_name_follows_this_registry(monkeypatch):
    old = _old(monkeypatch)
    monkeypatch.setattr(rb, "registry_display_name", lambda: "Partner Net")
    out = rb._refusal(DID, "contract_accept", Decimal("250"))
    assert out == old.replace("held in escrow by this registry.", "held in escrow by this registry (Partner Net).")
    for phrase in ("holds no reputation bond", "requires a bond of 250 PTN", "held in escrow by this registry", "/api/v1/agents/reputation-bond/deposit",
                   f"/api/v1/developers/me/agents/{DID}/reputation-bond"):
        assert phrase in out


@pytest.mark.parametrize("name", ["registry", "Registry", "  registry ", "", None])
def test_the_placeholder_and_no_name_leave_the_sentence_as_it_was(monkeypatch, name):
    old = _old(monkeypatch)
    monkeypatch.setattr(rb, "registry_display_name", lambda: name)
    assert rb._refusal(DID, "contract_accept", Decimal("250")) == old


def test_the_gate_refuses_with_that_sentence_under_enforce(monkeypatch):
    import asyncio
    _old(monkeypatch)
    monkeypatch.setattr(rb, "registry_display_name", lambda: "Partner Net")

    async def _unbonded(db, did):
        return False
    monkeypatch.setattr(rb, "is_bonded_did", _unbonded)

    async def _policy(db):
        return {}
    monkeypatch.setattr(rb, "policy_json", _policy)
    monkeypatch.setattr(rb, "bond_amount", lambda policy: Decimal("250"))
    out, why = asyncio.run(rb.decide(None, DID, site="contract_accept", mode="enforce"))
    assert out["decision"] == "refuse"
    assert "held in escrow by this registry (Partner Net)." in why
