"""V0679 79-JS items 2 and 3 (session-lead's ruling, work room seq 3363): the registry card 0.8 is 0.7 with exactly one addition,
compliance.regulators beside the regulatory certificates: per issuer, the regulator's name, its demonstration mark and its console address.

- The step: every added field steps the newest shape (services/registry_card_versions). 0.8 is the newest and what this release pulls;
  0.6 stays the default; 0.6 and 0.7 stay served by ?version, byte for byte (each pinned below).
- The addition is covered by compliance.digest (a signed path) and, with the certificates, by the card's ETag; the cheap tag equals the
  build's for every shape, and a regulator's new console address moves the 0.8 tag only.
- The 0.8 schema is the console's doc folder's (specs/registry-card-v0.8.schema.json), vendored byte for byte; a 0.8 card validates.
RED before: no 0.8 shape (the version constants named 0.7 as the newest), no regulators, no 0.8 schema.
"""
import json
import pathlib

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from agentvault_registry.crud import crud_enforcement
from agentvault_registry.routers import registry_card as rc
from agentvault_registry.services import jurisdiction, regulatory_auth, regulatory_certificates, regulator_role
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services.registry_card_signer import signed_paths_for
from agentvault_registry.services.registry_card_versions import (
    REGISTRY_CARD_PULL_VERSION, REGISTRY_CARD_VERSION, REGISTRY_CARD_VERSION_07, REGISTRY_CARD_VERSION_FROZEN,
    REGISTRY_CARD_VERSIONS_SERVED, carries_regulators, default_card_version, requested_card_version, versions_served_by,
)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
CERT = "eyJ0eXAiOiJ0cC1yZWd1bGF0b3J5LWNlcnRpZmljYXRlK2p3cyJ9.eyJraW5kIjoidHAucmVndWxhdG9yeS5jZXJ0aWZpY2F0ZS52MSJ9.c2lnbmF0dXJl"
ROSA = {"trust_domain": "rosa.theprotocol.cloud", "regulator": "Rosa Regulator", "demonstration": True,
        "console_url": "https://rosa.theprotocol.cloud"}
PROFILE = {"name": "eu-provider-no-fiat", "version": 1, "features": {"fiat": False}, "declared_at": "2026-11-01T00:00:00+00:00"}


class _Rows:
    def scalar_one_or_none(self):
        return None

    def scalar(self):
        return 0

    def all(self):
        return []

    def first(self):
        return None

    def scalars(self):
        return self


class _Db:
    async def execute(self, *_a, **_k):
        return _Rows()


@pytest.fixture
def env(monkeypatch):
    """Every read of the card answered with nothing (as tests/test_registry_card_07_v0677.py), a declared profile, one held
    certificate and its regulator."""
    async def _empty(*_a, **_k):
        return {}

    async def _none(*_a, **_k):
        return None

    async def _no_auths(db):
        return []

    held = {"certs": [CERT], "regulators": [dict(ROSA)]}

    async def _certs(db):
        return list(held["certs"])

    async def _regulators(db, certificates=None):
        return [dict(r) for r in held["regulators"]]

    async def _profile(db, fresh=False):
        return dict(PROFILE)

    async def _not_regulator(*_a, **_k):
        return False

    monkeypatch.setattr(rcb, "_fetch_supply_audit", _empty)
    monkeypatch.setattr(rcb, "_fetch_fee_config", _empty)
    monkeypatch.setattr(rcb, "_build_stats_block", _empty)
    monkeypatch.setattr(rcb, "_FOUNDED_AT_CACHE", None)
    monkeypatch.setattr(crud_enforcement, "get_active_policy", _none)
    monkeypatch.setattr(jurisdiction, "get_profile", _profile)
    monkeypatch.setattr(regulatory_auth, "active_card_authorizations", _no_auths)
    monkeypatch.setattr(regulatory_certificates, "card_certificates", _certs)
    monkeypatch.setattr(regulatory_certificates, "card_regulators", _regulators)
    monkeypatch.setattr(regulator_role, "holds_role", _not_regulator)
    from agentvault_registry.services import teg_gates
    teg_gates._reset_for_tests()

    async def _teg_silent(now=None):
        return teg_gates.unknown()
    monkeypatch.setattr(teg_gates, "teg_gates", _teg_silent)
    for k in ("EXCHANGE_ENABLED", "EXCHANGE_SOLVENCY_CARD_ENABLED", "RC_PUBLISH_PEER_ROSTER", "SPIRE_BUNDLE_ENDPOINT",
              "REGISTRY_CARD_DEFAULT_VERSION", "IMAGE_TAG", "OPERATOR_DEFAULT_IMAGE_VERSION", "EXTERNAL_AUDITOR_ENDPOINT",
              "EXTERNAL_AUDITOR_FRAME", "READONLY_MODE", "PUBLIC_UI_URL", "PUBLIC_URL", "BASE_URL", "REGISTRY_ENVIRONMENT"):
        monkeypatch.delenv(k, raising=False)
    persona = rcb.operator_persona
    monkeypatch.setattr(rcb, "operator_persona", lambda stored, admin: {**persona(stored, admin), "display_name": "Example Frame"})
    return held


async def _build(version=None, sign=False):
    return json.loads(json.dumps(await rcb.build_registry_card(_Db(), sign=sign, version=version), default=str))


# ── the step

def test_the_versions_step_to_08_and_the_default_stays():
    assert (REGISTRY_CARD_VERSION_FROZEN, REGISTRY_CARD_VERSION_07, REGISTRY_CARD_VERSION, REGISTRY_CARD_PULL_VERSION) == ("0.6", "0.7", "0.8", "0.8")
    assert REGISTRY_CARD_VERSIONS_SERVED == ("0.6", "0.7", "0.8")
    assert default_card_version() == "0.6"
    assert [requested_card_version(v) for v in ("0.6", "0.7", "0.8", "0.9", None)] == ["0.6", "0.7", "0.8", "0.6", "0.6"]
    assert [versions_served_by(v) for v in ("0.6", "0.7", "0.8")] == [["0.6"], ["0.6", "0.7"], ["0.6", "0.7", "0.8"]]
    assert [carries_regulators(v) for v in ("0.6", "0.7", "0.8", "0.9")] == [False, False, True, False]


# ── the addition

async def test_the_08_card_carries_the_regulators_beside_the_certificates_and_validates(env):
    card = await _build("0.8")
    assert card["registry_card_version"] == "0.8"
    assert card["capabilities"]["registry_card_versions_served"] == ["0.6", "0.7", "0.8"]
    assert card["fees"]["economic_disclosure"]["spec_version"] == "v0.8"
    assert card["compliance"]["regulatory_certificates"] == [CERT]
    assert card["compliance"]["regulators"] == [ROSA]
    schema = json.loads((await rc.get_well_known_registry_card_schema(version="0.8")).body)
    assert schema["properties"]["registry_card_version"] == {"const": "0.8"}
    errors = sorted(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(card), key=lambda e: list(e.path))
    assert not errors, [f"{list(e.path)}: {e.message}" for e in errors[:5]]


async def test_the_regulators_are_signed_through_the_compliance_digest(env):
    card = await _build("0.8")
    assert card["compliance"]["digest"] == regulatory_auth.compliance_digest(card["compliance"])
    assert "compliance.digest" in signed_paths_for(card)
    env["regulators"][0]["console_url"] = "https://elsewhere.example"
    moved = await _build("0.8")
    assert moved["compliance"]["digest"] != card["compliance"]["digest"]          # a changed address is a changed signed leaf


async def test_no_certificates_no_regulators(env):
    env["certs"].clear()
    card = await _build("0.8")
    assert "regulators" not in (card.get("compliance") or {})
    assert "regulatory_certificates" not in (card.get("compliance") or {})


# ── 0.6 and 0.7, byte for byte

async def test_the_07_card_is_what_v0677_served_and_08_differs_by_the_one_addition(env):
    c07, c08 = await _build("0.7"), await _build("0.8")
    assert "regulators" not in c07["compliance"]
    assert c07["capabilities"]["registry_card_versions_served"] == ["0.6", "0.7"]
    assert c07["fees"]["economic_disclosure"]["spec_version"] == "v0.7"
    assert c07["compliance"]["digest"] == regulatory_auth.compliance_digest({k: v for k, v in c07["compliance"].items()})
    errors = list(Draft202012Validator(json.loads((await rc.get_well_known_registry_card_schema(version="0.7")).body),
                                       format_checker=FormatChecker()).iter_errors(c07))
    assert not errors, [f"{list(e.path)}: {e.message}" for e in errors[:5]]

    def strip(c):
        c = json.loads(json.dumps(c))
        c.pop("registry_card_version")
        c["capabilities"].pop("registry_card_versions_served")
        c["fees"]["economic_disclosure"].pop("spec_version")
        c["compliance"].pop("regulators", None)
        c["compliance"].pop("digest")
        for k in ("card_etag", "served_at", "next_card_refresh"):
            c["lifecycle"].pop(k, None)
        return c
    assert strip(c07) == strip(c08)


async def test_the_06_card_carries_nothing_new(env):
    c06 = await _build("0.6")
    assert c06["registry_card_version"] == "0.6"
    assert "regulators" not in c06["compliance"]
    assert c06["capabilities"]["registry_card_versions_served"] == ["0.6"]
    assert "posture" not in c06


# ── the tag

async def test_each_shape_has_its_own_tag_and_the_cheap_path_equals_the_build(env):
    for v in ("0.6", "0.7", "0.8"):
        card = await rcb.build_registry_card(_Db(), sign=False, version=v)
        assert await rcb.compute_serve_etag(_Db(), version=v) == card["lifecycle"]["card_etag"], v


async def test_a_regulators_new_address_moves_the_08_tag_only(env):
    before = {v: await rcb.compute_serve_etag(_Db(), version=v) for v in ("0.6", "0.7", "0.8")}
    env["regulators"][0]["console_url"] = "https://elsewhere.example"
    after = {v: await rcb.compute_serve_etag(_Db(), version=v) for v in ("0.6", "0.7", "0.8")}
    assert after["0.8"] != before["0.8"]
    assert after["0.6"] == before["0.6"] and after["0.7"] == before["0.7"]


# ── one source

def test_the_08_schema_served_is_the_doc_folders():
    vendored = SRC / "static_schemas" / "registry_card_v0.8.schema.json"
    published = SRC / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "specs" / "registry-card-v0.8.schema.json"
    assert vendored.read_bytes() == published.read_bytes()


async def test_the_07_schema_is_still_served_for_07():
    schema = json.loads((await rc.get_well_known_registry_card_schema(version="0.7")).body)
    assert schema["properties"]["registry_card_version"] == {"const": "0.7"}
    assert "regulators" not in schema["properties"]["compliance"]["properties"]
