"""V0687 87-TG: the registry an identity names is looked for in that identity's own trust domain (services/contract_xframe.registry_in_identity).

The peers below are the ones the production registries and the sandbox hold of each other, read on 2026-12-19: each registry under the name, the type
and the trust domain its neighbour has on record for it. The statements that run are the product's own (sqlite takes the same `:name` placeholders).
"""
from __future__ import annotations

import logging
import sqlite3
from types import SimpleNamespace

import pytest

from agentvault_registry import peer_name_check as check
from agentvault_registry.services import contract_xframe as xf

EU, ASIA, ROSA, NILA = "eu.theprotocol.cloud", "asia.theprotocol.cloud", "rosa.theprotocol.cloud", "nila.theprotocol.cloud"
ALPHA, BETA, REGULATOR = "sandbox-a.theprotocol.cloud", "sandbox-b.theprotocol.cloud", "sandbox-r.theprotocol.cloud"
STRANGER = "registry.example.org"

OPERATORS = {"amsterdam": EU, "lisbon": EU, "shenzhen": ASIA, "hochiminh": ASIA, "sbxalphaop": ALPHA, "sbxbetaop": BETA}
FRAMES = {"EU": EU, "eu": EU, "ASIA": ASIA, "asia": ASIA, "Rosa Regulator": ROSA, "rosa": ROSA, "Nila Regulator": NILA, "nila": NILA,
          "Sandbox Alpha": ALPHA, "Sandbox Beta": BETA, "sandbox-r": REGULATOR}
HOME = {**FRAMES, **OPERATORS}

REGULATORS = {"Rosa Regulator": "discovered", "Nila Regulator": "discovered"}
NETWORK = {     # registry: (its own trust domain, what it holds: {a peer's name: its type})
    "eu": (EU, {"amsterdam": "cloud_operator", "lisbon": "cloud_operator", "asia": "frame", "rosa": "frame", "nila": "frame",
                "hochiminh": "discovered", "shenzhen": "discovered"}),
    "asia": (ASIA, {"hochiminh": "cloud_operator", "shenzhen": "cloud_operator", "EU": "frame", "Rosa Regulator": "frame", "Nila Regulator": "frame",
                    "amsterdam": "discovered", "lisbon": "discovered"}),
    "rosa": (ROSA, {"eu": "frame", "asia": "frame", "Nila Regulator": "discovered", "amsterdam": "discovered", "lisbon": "discovered",
                    "hochiminh": "discovered", "shenzhen": "discovered"}),
    "nila": (NILA, {"eu": "frame", "asia": "frame", "Rosa Regulator": "discovered", "amsterdam": "discovered", "lisbon": "discovered",
                    "hochiminh": "discovered", "shenzhen": "discovered"}),
    "amsterdam": (EU, {"EU": "frame", "asia": "frame", "lisbon": "discovered", "hochiminh": "discovered", "shenzhen": "discovered", **REGULATORS}),
    "lisbon": (EU, {"EU": "frame", "asia": "frame", "amsterdam": "discovered", "hochiminh": "discovered", "shenzhen": "discovered", **REGULATORS}),
    "shenzhen": (ASIA, {"ASIA": "frame", "eu": "frame", "hochiminh": "discovered", "amsterdam": "discovered", "lisbon": "discovered", **REGULATORS}),
    "hochiminh": (ASIA, {"ASIA": "frame", "eu": "frame", "shenzhen": "discovered", "amsterdam": "discovered", "lisbon": "discovered", **REGULATORS}),
    "sbx-alpha": (ALPHA, {"Sandbox Beta": "frame", "sandbox-r": "frame", "sbxalphaop": "cloud_operator", "sbxbetaop": "discovered"}),
    "sbx-beta": (BETA, {"Sandbox Alpha": "frame", "sandbox-r": "frame", "sbxbetaop": "cloud_operator", "sbxalphaop": "discovered"}),
    "sbxalphaop": (ALPHA, {"Sandbox Alpha": "frame", "Sandbox Beta": "frame", "sbxbetaop": "discovered"}),
    "sbxbetaop": (BETA, {"Sandbox Alpha": "frame", "Sandbox Beta": "frame", "sbxalphaop": "discovered"}),
}
COLUMNS = ("name", "status", "peer_type", "base_url", "spiffe_id", "trust_domain")


def peer(name, kind, td="", status="ACTIVE", **other):
    """One peer row as a registry holds it: an operator of its own carries the identity this frame gave it."""
    td = td or HOME[name]
    row = {"name": name, "status": status, "peer_type": kind, "trust_domain": td,
           "base_url": f"https://{name}.op.theprotocol.cloud:8443" if name in OPERATORS else f"https://{td}:8443",
           "spiffe_id": f"spiffe://{td}/operator/{name}/registry" if kind == "cloud_operator" else None, "cached_registry_card": None}
    return SimpleNamespace(**{**row, **other})


def held_by(registry):
    return [peer(name, kind) for name, kind in NETWORK[registry][1].items()]


class Session:
    """Just enough of an AsyncSession for the lookup's own statements."""

    def __init__(self, peers):
        self.db = sqlite3.connect(":memory:")
        self.db.execute(f"CREATE TABLE peer_registries ({', '.join(COLUMNS)})")
        self.db.executemany("INSERT INTO peer_registries VALUES (?,?,?,?,?,?)", [tuple(getattr(p, c) for c in COLUMNS) for p in peers])

    async def execute(self, statement, params=None):
        rows = self.db.execute(str(statement), params or {}).fetchall()
        return SimpleNamespace(first=lambda: rows[0] if rows else None, all=lambda: rows)


@pytest.fixture
def at(monkeypatch):
    """at(registry) or at(own trust domain, peers): who a value names there."""
    def there(registry, peers=None):
        own, rows = (registry, peers) if peers is not None else (NETWORK[registry][0], held_by(registry))
        monkeypatch.setenv("SPIRE_TRUST_DOMAIN", own)
        db = Session(rows)

        async def named(value):
            return await xf.resolve_peer_name(db, value)
        named.db = db
        return named
    return there


@pytest.mark.parametrize("registry", NETWORK)
async def test_every_registry_is_known_by_the_identity_it_presents(at, registry):
    named = at(registry)
    for name, kind in NETWORK[registry][1].items():
        td, slug = HOME[name], "-".join(name.lower().split())
        assert await named(f"spiffe://{td}/registry/{slug}") == name
        if name in OPERATORS:
            for identity in (f"spiffe://{td}/operator/{slug}/registry", f"SPIFFE://{td.upper()}/operator/{slug.upper()}/registry",
                             f"spiffe://{td}/service/registry-{slug}"):
                assert await named(identity) == name, identity
        else:       # a frame is its trust domain's frame row; the operators and the regulators hold each other's frames as discovered ones
            assert await named(f"spiffe://{td}/service/registry") == (name if kind == "frame" else None)
            assert await named(f"spiffe://{td}/service/registry-a") == (name if kind == "frame" else None)


@pytest.mark.parametrize("registry", NETWORK)
async def test_every_value_names_the_peer_it_named_before(at, registry):
    """Names as written and as slugs, addresses with and without their port, and each identity: the check that runs before a roll asks exactly this."""
    named = at(registry)
    asked = [v for p in held_by(registry) for v in check.values_of(p)]
    assert len(asked) > 8 * len(NETWORK[registry][1])
    for value in asked:
        assert await named(value) == await check.before(named.db, value), value


@pytest.mark.parametrize("registry", NETWORK)
async def test_a_name_under_another_trust_domain_is_another_registry(at, registry):
    named = at(registry)
    frames = {HOME[name]: name for name, kind in NETWORK[registry][1].items() if kind == "frame"}
    for name in NETWORK[registry][1]:
        slug = "-".join(name.lower().split())
        for td in {*HOME.values(), STRANGER} - {HOME[name]}:
            assert await named(f"spiffe://{td}/operator/{slug}/registry") is None, (td, slug)
            assert await named(f"spiffe://{td}/registry/{slug}") is None, (td, slug)
            assert await named(f"spiffe://{td}/service/registry-{slug}") == frames.get(td), (td, slug)     # a service of that frame, whatever its name


async def test_two_operators_of_one_name_are_told_apart(at):
    named = at(EU, [peer("amsterdam", "discovered"), peer("Amsterdam", "discovered", ASIA, base_url="https://amsterdam.example.org")])
    assert await named(f"spiffe://{EU}/operator/amsterdam/registry") == "amsterdam"
    assert await named(f"spiffe://{ASIA}/operator/amsterdam/registry") == "Amsterdam"


@pytest.mark.parametrize("kind", ["frame", "partner"])
async def test_an_operator_is_never_its_frame(at, kind):
    named = at(EU, [peer("north", kind, "north.example.org")])
    assert await named("spiffe://north.example.org/operator/north/registry") is None
    assert await named("spiffe://north.example.org/registry/north") == "north"


async def test_a_licence_names_an_operator_of_the_frame_that_issued_it(at, monkeypatch):
    licence = "spiffe://theprotocol.cloud/service/registry-did:theprotocol:cloud:"
    named = at("eu")
    assert await named(licence + "amsterdam") == "amsterdam"
    assert [await named(licence + other) for other in ("shenzhen", "asia", "nobody")] == [None, None, None]
    assert await at("asia")(licence + "shenzhen") == "shenzhen"
    monkeypatch.delenv("SPIRE_TRUST_DOMAIN")
    assert await named(licence + "amsterdam") is None, "a registry that does not know its own trust domain can not tell whose operator it is"


async def test_a_peer_without_a_trust_domain_on_record_answers_to_no_identity(at, monkeypatch, caplog):
    nowhere = peer("amsterdam", "discovered", EU, trust_domain=None)
    named = at(EU, [nowhere, peer("asia", "frame")])
    with caplog.at_level(logging.WARNING, logger=xf.logger.name):
        assert await named(f"spiffe://{EU}/operator/amsterdam/registry") is None
        monkeypatch.delenv("SPIRE_TRUST_DOMAIN")
        assert await named("spiffe://theprotocol.cloud/service/registry-did:theprotocol:cloud:amsterdam") is None, "two unknown trust domains are not one"
    said = [r.getMessage() for r in caplog.records if "cannot resolve" in r.getMessage()]
    assert len(said) == 2, said
    assert EU in said[0] and "the peer row 'amsterdam' is of none on record" in said[0]
    assert await named("amsterdam") == "amsterdam" == await named("https://amsterdam.op.theprotocol.cloud")


async def test_the_refusal_names_both_trust_domains_in_one_line(at, caplog):
    with caplog.at_level(logging.WARNING, logger=xf.logger.name):
        assert await at("eu")(f"spiffe://{STRANGER}/operator/shenzhen/registry") is None
    said = [r.getMessage() for r in caplog.records if "cannot resolve" in r.getMessage()]
    assert len(said) == 1 and f"it names a registry of trust domain {STRANGER}; the peer row 'shenzhen' is of {ASIA}" in said[0], said


async def test_an_address_is_read_as_before(at):
    named = at("eu")
    for address in ("https://amsterdam.op.theprotocol.cloud", "https://amsterdam.op.theprotocol.cloud:8443/", "https://amsterdam.op.theprotocol.cloud:31300"):
        assert await named(address) == "amsterdam"
    assert await named("https://nobody.op.theprotocol.cloud") is None
