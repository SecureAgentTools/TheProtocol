"""V0673 73-P5a (order gwo_758d1bb1589c8666e29e7729; design 2 section 3.4, his answer 3): the region a registry declares rides its SIGNED card.

Through the real builder and the real signer (a throwaway key), as a receiving peer verifies it:
  * a stored operator.region is served on the card, signed as one more leaf (the card's own signed_canonical names it), and the published schema takes it
  * a registry that declares none serves no region and signs exactly the paths it always signed
  * a peer that edits or drops the region breaks the signature
  * the entity tag turns with the region (so peers re-pull when it changes), and the 304 path and the full build agree
  * the admin card rail refuses a malformed region
RED before: the field did not exist (the PUT refused it as an extra, the published schema refused it).
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from agentvault_registry import schemas
from agentvault_registry.routers import registry_card as rc
from agentvault_registry.services import registry_card_builder as rcb
from agentvault_registry.services import registry_card_signer as signer
from tests.test_v0660_d_card_block import PUBLISHED, _peer_verifies, _quiet_card, _Rows, _signed  # noqa: F401  (the fixture is autouse here too)


class _Row(_Rows):
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class _Db:
    """The registry's own card row comes back for the card query; everything else is as empty as the card tests' own fake."""

    def __init__(self, operator=None):
        self._row = (SimpleNamespace(card_json={"operator": dict(operator)}, card_etag="x", updated_at=None, updated_by=None)
                     if operator is not None else None)

    async def execute(self, stmt, *_a, **_k):
        return _Row(self._row) if "FROM registry_card WHERE" in " ".join(str(stmt).split()) else _Rows()


async def served(monkeypatch, operator=None):
    return json.loads(json.dumps(await rcb.build_registry_card(_Db(operator), sign=False), default=str))


async def test_a_declared_region_is_served_and_signed_as_one_more_leaf(monkeypatch):
    card = await served(monkeypatch, {"region": "de", "latitude": 50.8, "longitude": 4.3})
    assert card["operator"]["region"] == "de"
    signed, jwk = await _signed(monkeypatch, card)
    assert signed["signature"]["signed_canonical"] == [*signer.SIGNED_CANONICAL_PATHS, "operator.region"]
    assert _peer_verifies(signed, jwk)
    edited = copy.deepcopy(signed)
    edited["operator"]["region"] = "us"
    assert not _peer_verifies(edited, jwk), "a peer that edits the declared region breaks the signature"
    dropped = copy.deepcopy(signed)
    del dropped["operator"]["region"]
    assert not _peer_verifies(dropped, jwk), "and so does one that drops it from a card that declared it"


async def test_a_registry_that_declares_none_serves_none_and_signs_what_it_always_signed(monkeypatch):
    for operator in (None, {"latitude": 50.8, "longitude": 4.3}, {"region": None}, {"region": ""}):
        card = await served(monkeypatch, operator)
        assert not card["operator"].get("region"), operator
        signed, jwk = await _signed(monkeypatch, card)
        assert signed["signature"]["signed_canonical"] == list(signer.SIGNED_CANONICAL_PATHS), operator
        assert _peer_verifies(signed, jwk)


async def test_the_published_schema_takes_the_region_and_refuses_a_malformed_one(monkeypatch):
    monkeypatch.setattr(rc, "_SCHEMA_V06_BODY", None)
    schema = json.loads((await rc.get_well_known_registry_card_schema()).body)
    assert schema == json.loads(PUBLISHED.read_text(encoding="utf-8"))
    check = Draft202012Validator(schema, format_checker=FormatChecker())
    card = await served(monkeypatch, {"region": "de-by"})
    assert [e.message for e in check.iter_errors(card)] == []
    for bad in ("DE", "germany", "d", "de-"):
        card["operator"]["region"] = bad
        assert any("region" in list(map(str, e.absolute_path)) for e in check.iter_errors(card)), bad


async def test_the_entity_tag_turns_with_the_region_and_the_304_path_agrees(monkeypatch):
    tags = {}
    for name, operator in (("none", None), ("de", {"region": "de"}), ("fr", {"region": "fr"}), ("de2", {"region": "de"})):
        card = await rcb.build_registry_card(_Db(operator), sign=False)
        tags[name] = card["lifecycle"]["card_etag"]
        assert tags[name] == await rcb.compute_serve_etag(_Db(operator)), name
    assert tags["none"] != tags["de"] != tags["fr"] and tags["none"] != tags["fr"], "a region edit must make peers re-pull"
    assert tags["de"] == tags["de2"], "the same region, the same tag"


def test_the_admin_card_rail_takes_a_well_formed_region_and_refuses_a_malformed_one():
    ok = schemas.RegistryCardOperatorPut(operator={"display_name": "Op", "region": "de"})
    assert ok.operator.region == "de"
    for bad in ("DE", "germany", "de_by", "", "de-by-x"):
        with pytest.raises(Exception) as e:
            schemas.RegistryCardOperatorPut(operator={"display_name": "Op", "region": bad})
        assert "extra_forbidden" not in str(e.value), bad


def test_a_save_that_does_not_name_the_region_keeps_it_and_an_explicit_null_clears_it():
    """The card editor's save sends the operator fields it owns and not this one: the deep merge must keep the stored region, a new value replaces it, a null clears it."""
    from agentvault_registry.routers.admin_registry_card import merge_operator_card_patch as merge
    stored = {"operator": {"display_name": "Op", "region": "de", "bio": "old"}}

    def put(operator):
        body = schemas.RegistryCardOperatorPut(operator=operator).model_dump(exclude_unset=True, exclude_none=False)
        return merge(stored, body)["operator"]
    assert put({"display_name": "Op", "bio": "new"}) == {"display_name": "Op", "region": "de", "bio": "new"}, "the editor's save keeps the region"
    assert put({"display_name": "Op", "region": "fr"})["region"] == "fr"
    assert put({"display_name": "Op", "region": None})["region"] is None
