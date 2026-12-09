"""V0680 80-RC (session-lead's ruling, work room 2026-11-30 02:04Z): the regulated act is renamed exchange.launch, but the registry card's
shapes are frozen. 0.6, 0.7 and 0.8 list the act ids in their schemas (V0679 peers and kit beta.40 validate against them), so every shape
keeps naming the launch act exchange.ipo, however a profile or a record stores it, and no card states the two gates' modes; a reader maps
exchange.ipo to exchange.launch through regulation_catalogue's aliases. Putting the modes and the new id on the card waits for a later card
step. /public/registry-config publishes the modes (services/registry_card_posture.regulation_fields), which the console reads for this
registry's own card.
RED before: a profile stored under exchange.launch (as a V0680 PUT stores it) was refused by the validator, and nothing published the modes.
"""
import ast
import datetime as dt
import json
import pathlib
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from agentvault_registry.crud import crud_enforcement
from agentvault_registry.routers import registry_card as rc
from agentvault_registry.services import jurisdiction, regulatory_auth, regulatory_certificates, regulator_role
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services.registry_card_posture import POSTURE_KEYS, REGULATION_POSTURE_KEYS, regulation_fields
from agentvault_registry.services.registry_card_versions import REGISTRY_CARD_VERSION, REGISTRY_CARD_VERSIONS_SERVED

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
BASE = {"name": "eu-provider-no-fiat", "version": 1, "features": {"fiat": False}, "declared_at": "2026-11-01T00:00:00+00:00"}
DECL = {"authority": "Example Authority", "mode": "enforce"}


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
    """Every read of the card answered with nothing (as tests/test_registry_card_08_v0679.py); the stored profile is the test's."""
    async def _empty(*_a, **_k):
        return {}

    async def _none(*_a, **_k):
        return None

    async def _no_certs(db, **_k):
        return []

    stored = {"profile": dict(BASE)}

    async def _profile(db, fresh=False):
        return json.loads(json.dumps(stored["profile"]))

    async def _not_regulator(*_a, **_k):
        return False

    monkeypatch.setattr(rcb, "_fetch_supply_audit", _empty)
    monkeypatch.setattr(rcb, "_fetch_fee_config", _empty)
    monkeypatch.setattr(rcb, "_build_stats_block", _empty)
    monkeypatch.setattr(rcb, "_FOUNDED_AT_CACHE", None)
    monkeypatch.setattr(crud_enforcement, "get_active_policy", _none)
    monkeypatch.setattr(jurisdiction, "get_profile", _profile)
    monkeypatch.setattr(regulatory_certificates, "card_certificates", _no_certs)
    monkeypatch.setattr(regulatory_certificates, "card_regulators", _no_certs)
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
    return stored


def _row(action):
    now = dt.datetime.now(dt.timezone.utc)
    return SimpleNamespace(id="a1", action=action, subject_ref=None, authority="Example Authority", jurisdiction="DE", reference_id="R-1",
                           valid_from=now - dt.timedelta(days=1), valid_until=None, evidence_hash=None, contract_ref=None, status="active")


async def _build(version):
    return json.loads(json.dumps(await rcb.build_registry_card(_Db(), sign=False, version=version), default=str))


def test_the_card_does_not_step():
    assert REGISTRY_CARD_VERSION == "0.8" and REGISTRY_CARD_VERSIONS_SERVED == ("0.6", "0.7", "0.8")


@pytest.mark.parametrize("stored_as", ["exchange.ipo", "exchange.launch"])
async def test_every_shape_names_the_launch_act_as_it_was_published_and_validates(env, monkeypatch, stored_as):
    """A profile stored before V0680 (exchange.ipo) and one stored since (exchange.launch) give every shape the same act ids."""
    env["profile"] = {**BASE, "requires_authorization": {stored_as: dict(DECL), "fiat.lane": {**DECL, "scope": "registry"}}}

    async def _auths(db):
        return [{"action": regulatory_auth.card_action(stored_as), "subject_ref": None, "authority": "A", "jurisdiction": "DE",
                 "reference_id": "R-1", "valid_from": "2026-11-01T00:00:00+00:00", "valid_until": None, "evidence_hash": None,
                 "contract_ref": None}]
    monkeypatch.setattr(regulatory_auth, "active_card_authorizations", _auths)
    for v in REGISTRY_CARD_VERSIONS_SERVED:
        card = await _build(v)
        acts = card["compliance"]["jurisdiction_profile"]["regulated_actions"]
        assert list(acts) == ["exchange.ipo", "fiat.lane"], (v, list(acts))
        assert acts["exchange.ipo"]["scope"] == "per_subject"
        assert [a["action"] for a in card["compliance"]["regulatory_authorizations"]] == ["exchange.ipo"]
        assert "exchange.launch" not in json.dumps(card)
        assert tuple(card.get("posture") or ()) in ((), POSTURE_KEYS)                       # no mode on any shape
        schema = json.loads((await rc.get_well_known_registry_card_schema(version=v)).body)
        errors = list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(card))
        assert not errors, (v, [f"{list(e.path)}: {e.message}" for e in errors[:5]])


async def test_the_cards_authorizations_name_the_published_id_for_a_row_stored_under_the_current_one(monkeypatch):
    async def _list(db, include_revoked=False):
        return [_row("exchange.launch"), _row("fiat.lane")]

    async def _contracts(db, refs):
        return {}
    monkeypatch.setattr(regulatory_auth, "list_authorizations", _list)
    monkeypatch.setattr(regulatory_auth, "load_attestation_contracts", _contracts)
    pub = await regulatory_auth.active_card_authorizations(_Db())
    assert [a["action"] for a in pub] == ["exchange.ipo", "fiat.lane"]
    # the API's own shape (the admin page, the public list) names the current id
    assert regulatory_auth.to_public(_row("exchange.ipo"))["action"] == "exchange.launch"


def test_registry_config_publishes_the_modes_and_the_card_does_not():
    tree = ast.parse((SRC / "main.py").read_text())
    assert "_regulation_fields" in {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    builder = (SRC / "services" / "registry_card_builder.py").read_text()
    assert "regulation_fields" not in builder
    assert tuple(regulation_fields()) == REGULATION_POSTURE_KEYS == ("jurisdiction_mode", "regulatory_certificates_mode")


def test_a_mode_is_stated_as_the_gate_acts_on_it(monkeypatch):
    """Any jurisdiction mode but off and enforce observes (check_jurisdiction), and the certificates' reader normalizes its own."""
    for raw, said in (("off", "off"), ("shadow", "shadow"), ("enforce", "enforce"), ("observe", "shadow")):
        monkeypatch.setattr(jurisdiction, "mode", lambda raw=raw: raw)
        assert regulation_fields()["jurisdiction_mode"] == said, raw
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "bogus")
    assert regulation_fields()["regulatory_certificates_mode"] == "off"
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "enforce")
    assert regulation_fields()["regulatory_certificates_mode"] == "enforce"
