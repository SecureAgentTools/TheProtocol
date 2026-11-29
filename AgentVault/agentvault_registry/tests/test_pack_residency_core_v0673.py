"""V0673 73-P5a (order gwo_758d1bb1589c8666e29e7729; design 2 section 3.4, his answer 3): the registry's declared REGION and the residency decision, without a database.

  * `operator.region` is a code of the pack's own shape (`de`, `de-by`: lowercase letters, an optional subdivision), set through the card's operator block; anything else is
    refused at the card's PUT. It is a SIGNED leaf of the card, but only while the card carries it: a registry that declares none signs exactly the list it signed before
    (byte-identical signed_canonical), a registry that declares one signs the leaf, and editing it breaks the signature.
  * `pack_rules.residency_decision(settings, far_region)` (pure): the decision of an organization's `data_residency` packs for ONE far registry: allowed (None), refused
    (an enforced pack whose regions do not hold the far registry's region, or whose far registry declares none: what cannot be verified fails closed) or would-refuse (the
    same on a shadow pack: counted, never refused). A country allows its subdivisions (`de` allows `de-by`); a subdivision does not allow its country. Two packs: the regions
    EVERY pack allows. The frame's off decides nothing.
RED before: neither the field nor the decision existed.
"""
from __future__ import annotations

import pytest

from agentvault_registry import schemas
from agentvault_registry.services import pack_rules as pr
from agentvault_registry.services import registry_card_signer as rcs


def op(**kw):
    return schemas.RegistryCardOperator(**kw)


@pytest.mark.parametrize("code", ["de", "be", "de-by", "us-ca", "gb-eng"])
def test_a_well_formed_region_is_accepted(code):
    assert op(region=code).region == code


@pytest.mark.parametrize("code", ["DE", "germany", "d", "de-", "de_by", "de-b", "123", "de-by-x", ""])
def test_a_malformed_region_is_refused_at_the_cards_put(code):
    with pytest.raises(Exception) as e:
        op(region=code)
    assert "extra_forbidden" not in str(e.value), "refused for its shape, not because the field does not exist (RED before: it did not)"


def test_a_registry_with_no_region_signs_exactly_the_list_it_signed_before():
    card = {"registry_card_version": "0.6", "operator": {"display_name": "Op", "latitude": 50.8}}
    assert rcs.signed_paths_for(card) == rcs.SIGNED_CANONICAL_PATHS
    assert rcs.signed_paths_for({"operator": {"region": None}}) == rcs.SIGNED_CANONICAL_PATHS
    assert rcs.signed_paths_for({"operator": {"region": ""}}) == rcs.SIGNED_CANONICAL_PATHS


def test_a_declared_region_is_a_signed_leaf_and_editing_it_changes_what_is_signed():
    card = {"operator": {"region": "de", "latitude": 50.8}}
    paths = rcs.signed_paths_for(card)
    assert paths == [*rcs.SIGNED_CANONICAL_PATHS, "operator.region"]
    before = rcs.extract_paths(card, paths)
    after = rcs.extract_paths({"operator": {"region": "us", "latitude": 50.8}}, paths)
    assert before != after, "a card that edits its declared region must break its signature"


# ── the decision ─────────────────────────────────────────────────────────────────────────────────

def packs(*rules):
    """settings with one pack per (regions, mode)."""
    return {"compliance_packs": {f"p{i}": {"data_residency": {"regions": r, "mode": m}} for i, (r, m) in enumerate(rules)}}


@pytest.fixture(autouse=True)
def _frame(monkeypatch):
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")


def test_inside_the_regions_is_allowed_and_outside_is_refused_under_enforce():
    s = packs((["de", "fr"], "enforce"))
    assert pr.residency_decision(s, "de") is None
    assert pr.residency_decision(s, "fr") is None
    d = pr.residency_decision(s, "us")
    assert d and d.outcome == "refused" and d.pack == "p0" and d.regions == ["de", "fr"] and d.far_region == "us"


def test_a_registry_that_declares_no_region_is_outside_every_list_under_enforce():
    s = packs((["de"], "enforce"))
    for undeclared in (None, "", "  "):
        d = pr.residency_decision(s, undeclared)
        assert d and d.outcome == "refused" and d.far_region is None, undeclared


def test_a_shadow_pack_counts_and_never_refuses():
    s = packs((["de"], "shadow"))
    assert pr.residency_decision(s, "us").outcome == "would_refuse"
    assert pr.residency_decision(s, None).outcome == "would_refuse"
    assert pr.residency_decision(s, "de") is None


def test_a_country_allows_its_subdivisions_and_a_subdivision_does_not_allow_its_country():
    assert pr.residency_decision(packs((["de"], "enforce")), "de-by") is None
    assert pr.residency_decision(packs((["de-by"], "enforce")), "de") .outcome == "refused"
    assert pr.residency_decision(packs((["de-by"], "enforce")), "de-by") is None
    assert pr.residency_decision(packs((["de"], "enforce")), "dex") .outcome == "refused", "a prefix is not a subdivision"


def test_two_packs_allow_what_every_pack_allows_and_an_enforced_one_decides_first():
    both = packs((["de", "fr", "be"], "enforce"), (["de", "be", "nl"], "enforce"))
    assert pr.residency_decision(both, "de") is None and pr.residency_decision(both, "be") is None
    assert pr.residency_decision(both, "fr").outcome == "refused", "fr is in only one of the two"
    assert pr.residency_decision(both, "nl").outcome == "refused"
    mixed = packs((["de"], "shadow"), (["fr"], "enforce"))
    d = pr.residency_decision(mixed, "de")
    assert d.outcome == "refused" and d.pack == "p1", "the enforced pack refuses de even though the shadow pack allows it"
    assert pr.residency_decision(mixed, "fr").outcome == "would_refuse", "the shadow pack would refuse fr, the enforced one allows it"


def test_the_case_and_spaces_of_a_declared_region_do_not_decide():
    assert pr.residency_decision(packs((["de"], "enforce")), " DE ") is None


def test_the_frames_off_and_an_organization_with_no_residency_pack_decide_nothing(monkeypatch):
    s = packs((["de"], "enforce"))
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    assert pr.residency_decision(s, "us") is None
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    assert pr.residency_decision({}, "us") is None
    assert pr.residency_decision({"compliance_packs": {"p": {"retention": {"chat_message_days": 7, "mode": "enforce"}}}}, "us") is None


def test_the_frames_shadow_lowers_an_enforced_rule_to_would_refuse(monkeypatch):
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    assert pr.residency_decision(packs((["de"], "enforce")), "us").outcome == "would_refuse"
