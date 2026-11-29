"""V0679 79-JS items 2 and 3: what the card says about each regulator of the certificates it publishes (card 0.8,
compliance.regulators), read by services/regulatory_certificates.card_regulators.

Per issuer, in the certificates' order: the regulator's name as this registry knows it (its peer name, as held_view's `regulator`, else
its trust domain), its demonstration mark (any of its certificates marked), and its console address from the frame manifest (https only;
None when this registry knows none). Nothing while the receiving mode is off. RED before: no such function.
"""
import asyncio
import types

import pytest

from agentvault_registry.services import regulatory_certificates as rc


SUBJECT = {"trust_domain": "asia.theprotocol.cloud", "name": "ASIA"}   # a frame's certificate naming this registry (79-OPC)


def _row(td, name, demo, h="h", subject=None):
    payload = {"subject": dict(subject or SUBJECT)}
    if demo:
        payload["demonstration"] = True
    return types.SimpleNamespace(issuer_trust_domain=td, issuer_name=name, payload=payload, jws=h, hash=h)


@pytest.fixture
def held(monkeypatch):
    state = {"rows": [], "manifest": None, "mode": "shadow"}

    async def _live(db):
        return list(state["rows"])

    async def _manifest():
        return state["manifest"]
    async def _ident(db):
        return {"trust_domain": "asia.theprotocol.cloud", "operator": False, "own": {"asia"}, "operators": {"shenzhen"}}
    monkeypatch.setattr(rc, "live_held", _live)
    monkeypatch.setattr(rc, "own_identity", _ident)
    monkeypatch.setattr(rc, "mode", lambda: state["mode"])
    from agentvault_registry.core import federation_view as fv
    monkeypatch.setattr(fv, "manifest_now", _manifest)
    return state


def _run(coro):
    return asyncio.run(coro)


def test_one_entry_per_regulator_with_its_name_mark_and_console(held):
    held["rows"] = [_row("rosa.theprotocol.cloud", "Rosa Regulator", True, "a"), _row("rosa.theprotocol.cloud", "Rosa Regulator", True, "b")]
    held["manifest"] = {"self": {"trust_domain": "asia.theprotocol.cloud", "console_url": "https://asia.theprotocol.cloud"},
                        "peers": [{"trust_domain": "rosa.theprotocol.cloud", "console_url": "https://rosa.theprotocol.cloud/"}]}
    assert _run(rc.card_regulators(None)) == [{"trust_domain": "rosa.theprotocol.cloud", "regulator": "Rosa Regulator",
                                               "demonstration": True, "console_url": "https://rosa.theprotocol.cloud"}]


def test_two_regulators_in_the_certificates_order_and_a_real_one_is_not_marked(held):
    held["rows"] = [_row("finma.example", "FINMA Frame", False), _row("rosa.theprotocol.cloud", "Rosa Regulator", True)]
    held["manifest"] = {"self": {}, "peers": [{"trust_domain": "finma.example", "public_url": "https://finma.example"}]}
    out = _run(rc.card_regulators(None))
    assert [(r["trust_domain"], r["demonstration"], r["console_url"]) for r in out] == [
        ("finma.example", False, "https://finma.example"), ("rosa.theprotocol.cloud", True, None)]


def test_a_regulator_with_any_marked_certificate_is_marked(held):
    held["rows"] = [_row("rosa.theprotocol.cloud", "Rosa Regulator", False), _row("rosa.theprotocol.cloud", "Rosa Regulator", True)]
    assert _run(rc.card_regulators(None))[0]["demonstration"] is True


def test_no_peer_name_reads_the_trust_domain_and_an_unreadable_manifest_leaves_no_address(held):
    held["rows"] = [_row("Rosa.Theprotocol.Cloud", None, True)]

    async def _broken():
        raise RuntimeError("the database cannot be read")
    from agentvault_registry.core import federation_view as fv
    fv.manifest_now = _broken  # the fixture's monkeypatch restores it
    out = _run(rc.card_regulators(None))
    assert out == [{"trust_domain": "rosa.theprotocol.cloud", "regulator": "rosa.theprotocol.cloud", "demonstration": True, "console_url": None}]


def test_an_address_that_is_not_https_is_not_published(held):
    held["rows"] = [_row("rosa.theprotocol.cloud", "Rosa Regulator", True)]
    held["manifest"] = {"self": {}, "peers": [{"trust_domain": "rosa.theprotocol.cloud", "console_url": "http://rosa:8000"}]}
    assert _run(rc.card_regulators(None))[0]["console_url"] is None


def test_nothing_while_the_mode_is_off_or_nothing_is_held(held):
    held["rows"] = [_row("rosa.theprotocol.cloud", "Rosa Regulator", True)]
    held["mode"] = "off"
    assert _run(rc.card_regulators(None)) == []
    held["mode"] = "shadow"
    held["rows"] = []
    assert _run(rc.card_regulators(None)) == []


# V0679 79-JS with 79-OPC (session-lead, work room seq 3395): the regulators are read from exactly the rows the card publishes
def test_a_held_row_that_does_not_name_this_registry_adds_no_regulator(held):
    held["rows"] = [_row("rosa.theprotocol.cloud", "Rosa Regulator", True, "mine"),
                    _row("finma.example", "FINMA Frame", False, "an-operators", subject={"trust_domain": "asia.theprotocol.cloud", "name": "Shenzhen"})]
    assert _run(rc.card_certificates(None)) == ["mine"]
    assert [r["trust_domain"] for r in _run(rc.card_regulators(None))] == ["rosa.theprotocol.cloud"]


def test_the_regulators_follow_the_certificates_the_card_publishes(held):
    """The build passes the certificates it publishes: a regulator whose certificate is not among them is not named."""
    held["rows"] = [_row("rosa.theprotocol.cloud", "Rosa Regulator", True, "a"), _row("finma.example", "FINMA Frame", False, "b")]
    assert [r["trust_domain"] for r in _run(rc.card_regulators(None, certificates=["a"]))] == ["rosa.theprotocol.cloud"]
    assert _run(rc.card_regulators(None, certificates=[])) == []
