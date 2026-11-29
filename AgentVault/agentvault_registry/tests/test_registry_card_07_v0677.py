"""V0677 77-K1: the registry card 0.7 (design 7, sessionlogs2026/DESIGN_2026-11-25_REGISTRY_CARD.md, parts K1-K4, K6-K9).

- K1: one constant per shape; the builder types no version.
- K2: the ETag covers the software version and the regulatory certificates, on the cheap 304 path and in the build: a
  peer's conditional pull after a release roll or a certificate withdrawn gets the new card (V0676 answered 304).
- K3: the card and the release page read the software version from one reader.
- K4: the 0.7 card's signed posture block is the public configuration's own values (one function feeds both).
- K6, K7, K9: the 0.7 shape's derived links, status and residency, its corrected counts and retired fields, its
  identity.environment.
- K8: a card above the 32 KiB a peer accepts is not published; the newest shape falls back to the frozen one.
- The step: 0.6, frozen, stays the default; 0.7 is served only to a reader that asks; one switch flips the default.
"""
import ast
import json
import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from agentvault_registry.crud import crud_enforcement
from agentvault_registry.database import get_db
from agentvault_registry.routers import registry_card as rc
from agentvault_registry.services import jurisdiction, regulatory_auth, regulatory_certificates, regulator_role
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services import registry_card_validator
from agentvault_registry.services.registry_card_posture import POSTURE_KEYS, posture_fields
from agentvault_registry.services.registry_card_signer import SIGNED_CANONICAL_PATHS, signed_paths_for
from agentvault_registry.services.registry_card_versions import (
    REGISTRY_CARD_PULL_VERSION, REGISTRY_CARD_VERSION, REGISTRY_CARD_VERSION_FROZEN, default_card_version,
    requested_card_version,
)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"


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
    """Every read of the card answered with nothing, as tests/test_registry_card_served_schema.py does, plus the
    certificates and the regulator role this card reads."""
    async def _empty(*_a, **_k):
        return {}

    async def _none(*_a, **_k):
        return None

    async def _no_auths(db):
        return []

    certs = {"list": []}

    async def _certs(db):
        return list(certs["list"])

    async def _not_regulator(*_a, **_k):
        return False

    monkeypatch.setattr(rcb, "_fetch_supply_audit", _empty)
    monkeypatch.setattr(rcb, "_fetch_fee_config", _empty)
    monkeypatch.setattr(rcb, "_build_stats_block", _empty)
    monkeypatch.setattr(rcb, "_FOUNDED_AT_CACHE", None)
    monkeypatch.setattr(crud_enforcement, "get_active_policy", _none)
    monkeypatch.setattr(jurisdiction, "get_profile", _none)
    monkeypatch.setattr(regulatory_auth, "active_card_authorizations", _no_auths)
    monkeypatch.setattr(regulatory_certificates, "card_certificates", _certs)
    monkeypatch.setattr(regulator_role, "holds_role", _not_regulator)
    # V0677 77-K5: the posture's three TEG gates, as a TEG on an older release states them (it does not: null)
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
    monkeypatch.setattr(rcb, "operator_persona", lambda stored, admin: {**persona(stored, admin),
                                                                        "display_name": "Example Frame"})
    return certs


async def _build(version=None, sign=False):
    return json.loads(json.dumps(await rcb.build_registry_card(_Db(), sign=sign, version=version), default=str))


@pytest.fixture
def client(env, monkeypatch):
    monkeypatch.setattr(rc, "_CARD_CACHE", {})
    app = FastAPI()
    app.include_router(rc.router)

    async def _db():
        yield _Db()
    app.dependency_overrides[get_db] = _db
    c = TestClient(app)
    c.certs = env
    return c


# ── K1: one constant per shape

def test_the_versions_are_named_once_and_the_builder_types_none():
    # V0679 79-JS: 0.8 is the newest shape and what this release pulls; 0.7 stays served by ?version (tests/test_registry_card_08_v0679.py)
    assert (REGISTRY_CARD_VERSION_FROZEN, REGISTRY_CARD_VERSION, REGISTRY_CARD_PULL_VERSION) == ("0.6", "0.8", "0.8")
    builder = (SRC / "services" / "registry_card_builder.py").read_text(encoding="utf-8")
    assert '"0.6"' not in builder and '"0.7"' not in builder
    # the texts a reader sees (route summaries, the MCP tool's description, the admin tag) read the constants
    stale = ("self-describing v0.6", "Registry Card (v0.6)", "for Registry Card v0.6", "Registry Card v0.3 \u2014 Admin")
    for p in ("routers/registry_card.py", "mcp/tools_discovery.py", "routers/admin_registry_card.py"):
        text = (SRC / p).read_text(encoding="utf-8")
        assert not [w for w in stale if w in text], p
    from agentvault_registry.routers import admin_registry_card
    assert admin_registry_card.router.tags == [f"Registry Card v{REGISTRY_CARD_VERSION} (admin)"]


def test_the_default_is_the_frozen_shape_and_one_switch_flips_it(monkeypatch):
    monkeypatch.delenv("REGISTRY_CARD_DEFAULT_VERSION", raising=False)
    assert default_card_version() == "0.6" and requested_card_version(None) == "0.6"
    assert requested_card_version("0.7") == "0.7" and requested_card_version("0.9") == "0.6"   # V0679: 0.8 is served, 0.9 is not
    monkeypatch.setenv("REGISTRY_CARD_DEFAULT_VERSION", "0.7")
    assert requested_card_version(None) == "0.7" and requested_card_version("0.6") == "0.6"
    monkeypatch.setenv("REGISTRY_CARD_DEFAULT_VERSION", "1.0")   # a shape this registry does not serve is ignored
    assert default_card_version() == "0.6"


# ── the frozen 0.6 shape and the 0.7 shape

async def test_the_frozen_shape_carries_nothing_new_and_signs_what_it_signed(env):
    card = await _build()
    assert card["registry_card_version"] == "0.6"
    assert "posture" not in card and "auditor" not in card and "environment" not in card["identity"]
    assert card["capabilities"]["registry_card_versions_served"] == ["0.6"]
    assert "license_id" in card["federation"] and card["fees"]["economic_disclosure"]["spec_version"] == "v0.3"
    assert signed_paths_for(card) == SIGNED_CANONICAL_PATHS


async def test_the_newest_shape_validates_against_its_schema_and_signs_its_new_fields(env, monkeypatch):
    monkeypatch.setattr(rc, "_SCHEMA_BODIES", {})
    schema = json.loads((await rc.get_well_known_registry_card_schema(version="0.7")).body)
    assert schema["properties"]["registry_card_version"] == {"const": "0.7"}
    card = await _build("0.7")
    assert card["registry_card_version"] == "0.7" and card["identity"]["environment"] == "production"
    assert card["capabilities"]["registry_card_versions_served"] == ["0.6", "0.7"]
    errors = sorted(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(card), key=lambda e: list(e.absolute_path))
    assert [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in errors] == []
    paths = signed_paths_for(card)
    assert paths[:len(SIGNED_CANONICAL_PATHS)] == SIGNED_CANONICAL_PATHS
    assert "posture" in paths and "identity.environment" in paths
    # the 0.6 schema refuses it: a peer that validates by schema must never be handed it uninvited
    old = json.loads((await rc.get_well_known_registry_card_schema()).body)
    assert list(Draft202012Validator(old).iter_errors(card))


# ── K4: the posture is the public configuration's own values

async def test_the_posture_block_is_the_public_configurations_values(env):
    card = await _build("0.7")
    assert list(card["posture"]) == list(POSTURE_KEYS)
    assert card["posture"] == json.loads(json.dumps(await posture_fields()))
    assert card["identity"]["environment"] == card["posture"]["environment"]


async def test_every_posture_field_equals_the_public_configurations_value(env, monkeypatch):
    # the route itself, called as a reader calls it, with settings away from their defaults
    monkeypatch.setenv("REGISTRY_ENVIRONMENT", "sandbox")
    from agentvault_registry.routers import liability
    monkeypatch.setattr(liability.settings, "LIABILITY_MODE", "shadow")   # read from the settings object, not the process env
    monkeypatch.setenv("MINTING_AUTHORITY", "disabled")
    from agentvault_registry.main import app
    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/v1/public/registry-config")
    config = await route.endpoint()
    config = json.loads(config.body) if hasattr(config, "body") else json.loads(json.dumps(config, default=str))
    card = await _build("0.7")
    assert {k: config[k] for k in POSTURE_KEYS} == card["posture"]
    assert (card["posture"]["environment"], card["posture"]["liability_mode"], card["posture"]["is_federated_operator"]) == (
        "sandbox", "shadow", True)


def test_the_public_configuration_takes_these_keys_from_the_same_function():
    tree = ast.parse((SRC / "main.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "public_registry_config")
    ret = next(n for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict))
    spreads = [ast.unparse(v) for k, v in zip(ret.value.keys, ret.value.values) if k is None]
    assert "await _posture_fields()" in spreads
    own_keys = {k.value for k in ret.value.keys if isinstance(k, ast.Constant)}
    assert not own_keys & set(POSTURE_KEYS), own_keys & set(POSTURE_KEYS)


# ── K6, K7, K9: derived and corrected fields of the 0.7 shape

async def test_the_newest_shape_derives_links_status_and_residency(env, monkeypatch):
    monkeypatch.setenv("PUBLIC_UI_URL", "https://frame.example/ui")
    monkeypatch.setenv("READONLY_MODE", "true")
    monkeypatch.setenv("REGISTRY_ENVIRONMENT", "sandbox")
    persona = rcb.operator_persona
    monkeypatch.setattr(rcb, "operator_persona", lambda stored, admin: {**persona(stored, admin), "region": "eu-central"})

    async def _stats(db):
        return {"agent_count": 104, "native_agent_count": 6, "federated_agent_count": 157}
    monkeypatch.setattr(rcb, "_build_stats_block", _stats)
    card = await _build("0.7")
    assert card["links"]["terms_of_service"] == "https://frame.example/#/legal/terms"
    assert card["links"]["privacy_policy"] == "https://frame.example/#/legal/privacy"
    assert card["lifecycle"]["status"] == "degraded"
    assert card["commitments"]["data_residency"] == "eu-central"
    assert card["identity"]["environment"] == "sandbox"
    assert card["stats"]["agent_count"] == 163
    assert "license_id" not in card["federation"] and "license_status" not in card["federation"]
    assert card["fees"]["economic_disclosure"]["spec_version"] == "v0.7"
    frozen = await _build()   # the frozen shape keeps every typed value as it was
    assert frozen["stats"]["agent_count"] == 104 and frozen["lifecycle"]["status"] == "active"


async def test_the_auditor_is_named_and_no_verdict_is_guessed_without_its_frame_key(env, monkeypatch):
    monkeypatch.setenv("EXTERNAL_AUDITOR_ENDPOINT", "https://auditor.example")

    class _NoNetwork:
        def __init__(self, *a, **k):
            raise AssertionError("no frame key: the auditor is not asked")
    monkeypatch.setattr(rcb.httpx, "AsyncClient", _NoNetwork)
    card = await _build("0.7")
    assert card["auditor"] == {"url": "https://auditor.example", "frame": None, "last_verdict_at": None, "last_status": None}
    assert "auditor" not in await _build()


async def test_the_auditors_last_verdict_about_this_frame_is_read_and_kept_out_of_the_tag(env, monkeypatch):
    monkeypatch.setenv("EXTERNAL_AUDITOR_ENDPOINT", "https://auditor.example")
    monkeypatch.setenv("EXTERNAL_AUDITOR_FRAME", "eu")
    monkeypatch.setattr(rcb, "_CACHE", {})
    asked = []
    verdicts = {"eu": {"timestamp": "2026-11-25T19:00:00Z", "status": "OK", "delta": 0.0},
                "asia": {"timestamp": "2026-11-25T18:00:00Z", "status": "BREACH"}}

    class _Resp:
        status_code = 200

        def json(self):
            return verdicts

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            asked.append(url)
            return _Resp()
    monkeypatch.setattr(rcb.httpx, "AsyncClient", _Client)
    first = await rcb.build_registry_card(_Db(), sign=False, version="0.7")
    assert first["auditor"] == {"url": "https://auditor.example", "frame": "eu",
                                "last_verdict_at": "2026-11-25T19:00:00Z", "last_status": "OK"}
    verdicts["eu"] = {"timestamp": "2026-11-25T19:05:00Z", "status": "OK"}
    again = await rcb.build_registry_card(_Db(), sign=False, version="0.7")
    assert asked == ["https://auditor.example/api/auditor/latest"]   # read once, then cached
    assert again["lifecycle"]["card_etag"] == first["lifecycle"]["card_etag"]
    assert "auditor" not in signed_paths_for(first)


# ── K2: the tag covers the software version and the certificates; one tag per shape, equal on both paths

async def test_each_shape_has_its_own_tag_and_the_cheap_path_equals_the_build(env):
    for v in ("0.6", "0.7"):
        card = await rcb.build_registry_card(_Db(), sign=False, version=v)
        assert card["lifecycle"]["card_etag"] == await rcb.compute_serve_etag(_Db(), version=v), v
    assert await rcb.compute_serve_etag(_Db(), version="0.6") != await rcb.compute_serve_etag(_Db(), version="0.7")


def test_a_peers_conditional_pull_gets_the_new_card_after_a_release_roll(client, monkeypatch):
    monkeypatch.setenv("IMAGE_TAG", "TheProtocolReleaseV0676")
    first = client.get("/.well-known/registry-card.json")
    assert first.status_code == 200 and first.headers["x-registry-card-version"] == "0.6"
    tag = first.headers["etag"]
    assert client.get("/.well-known/registry-card.json", headers={"If-None-Match": tag}).status_code == 304   # control
    monkeypatch.setenv("IMAGE_TAG", "TheProtocolReleaseV0677")
    after = client.get("/.well-known/registry-card.json", headers={"If-None-Match": tag})
    assert after.status_code == 200 and after.json()["identity"]["software_version"] == "TheProtocolReleaseV0677"


def test_a_peers_conditional_pull_gets_the_new_card_after_a_certificate_is_withdrawn(client):
    client.certs["list"] = ["eyJhbGciOiJFZERTQSJ9.cert.sig"]
    held = client.get("/.well-known/registry-card.json")
    assert held.status_code == 200 and held.json()["compliance"]["regulatory_certificates"] == client.certs["list"]
    tag = held.headers["etag"]
    assert client.get("/.well-known/registry-card.json", headers={"If-None-Match": tag}).status_code == 304   # control
    client.certs["list"] = []
    after = client.get("/.well-known/registry-card.json", headers={"If-None-Match": tag})
    assert after.status_code == 200 and "compliance" not in after.json()


# ── K3: one reader for the software version

async def test_the_card_and_the_release_page_read_one_software_version(env, monkeypatch):
    from agentvault_registry.core.release_channel import running_versions
    monkeypatch.setenv("IMAGE_TAG", "TheProtocolReleaseV0677")
    card = await _build()
    assert running_versions()["software_version"] == card["identity"]["software_version"] == "TheProtocolReleaseV0677"


# ── the step: an older peer is never served 0.7 uninvited; a release that knows 0.7 asks for it

def test_an_older_peer_is_never_served_the_newest_shape_uninvited(client):
    newest = client.get("/.well-known/registry-card.json?version=0.7")
    assert newest.status_code == 200 and newest.json()["registry_card_version"] == "0.7"
    assert newest.headers["x-registry-card-version"] == "0.7"
    for url in ("/.well-known/registry-card.json", "/.well-known/registry-card.json?version=0.9"):   # V0679: 0.8 is served, 0.9 is not
        r = client.get(url)   # after the newest shape was built and cached: still the frozen one
        assert r.json()["registry_card_version"] == "0.6" and "posture" not in r.json(), url
    assert newest.headers["etag"] != client.get("/.well-known/registry-card.json").headers["etag"]


def test_the_default_flips_by_the_switch(client, monkeypatch):
    monkeypatch.setenv("REGISTRY_CARD_DEFAULT_VERSION", "0.7")
    assert client.get("/.well-known/registry-card.json").json()["registry_card_version"] == "0.7"


async def test_the_receiving_validator_accepts_both_shapes(env):
    # the puller's request (?version=0.7) and its signature check on a 0.7 card: tests/test_registry_card_sync_verification.py
    for v in ("0.6", "0.7"):
        card = await _build(v)
        assert registry_card_validator.validate_payload(card, len(json.dumps(card))) is None, v


# ── K8: the 32 KiB guard

async def test_a_card_above_what_a_peer_accepts_is_not_published(env, monkeypatch):
    monkeypatch.setattr(registry_card_validator, "MAX_CARD_BYTES", 2000)
    with pytest.raises(rcb.RegistryCardTooLarge) as exc:
        await rcb.build_registry_card(_Db(), sign=True, version="0.7")
    assert exc.value.limit == 2000 and exc.value.size > 2000


def test_the_newest_shape_falls_back_to_the_frozen_one_when_too_large(client, monkeypatch):
    real = rcb.build_registry_card

    async def _build_guarded(db, sign=True, include_internal=False, version=None):
        if version == "0.7":
            raise rcb.RegistryCardTooLarge(40000, 32768, "0.7")
        return await real(db, sign=sign, include_internal=include_internal, version=version)
    monkeypatch.setattr(rc, "build_registry_card", _build_guarded)
    r = client.get("/.well-known/registry-card.json?version=0.7")
    assert r.status_code == 200 and r.headers["x-registry-card-version"] == "0.6"


def test_a_frozen_card_too_large_is_refused_never_served(client, monkeypatch):
    async def _too_large(db, sign=True, include_internal=False, version=None):
        raise rcb.RegistryCardTooLarge(40000, 32768, version or "0.6")
    monkeypatch.setattr(rc, "build_registry_card", _too_large)
    r = client.get("/.well-known/registry-card.json")
    assert r.status_code == 503 and r.json()["error"] == "registry_card_too_large"
