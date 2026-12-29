"""V0690 90-RM: which mirrored cards belong to a network that is gone (services/peer_identity.gone_source_patterns).

Positive evidence only: a row taken down with a recorded reason and no row of that network up; a network is told by its trust
domain and its address's origin, never by one row's name. The forms below are the ones the rows and cards carry: a frame's
inactive twin under its card's name, a free sentence as the reason, the old "/service/registry" source, an operator's source,
a partner network whose treaty was ended.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from agentvault_registry.services.peer_identity import gone_source_patterns

OWN_TD = "eu.theprotocol.cloud"
OWN_URL = "https://eu.theprotocol.cloud"


def row(name, td, *, status="ACTIVE", reason=None, ptype="direct_peer", url=None, card=None, spiffe=None, rid=[0]):
    rid[0] += 1
    return SimpleNamespace(id=rid[0], name=name, trust_domain=td, status=status, deactivated_reason=reason, peer_type=ptype,
                           base_url=url if url is not None else f"https://{td}", cached_registry_card=card, spiffe_id=spiffe)


def gone(rows, source, own_td=OWN_TD, own_url=OWN_URL) -> bool:
    """What the listing's condition says of one source (Python's regex reads these patterns as Postgres does)."""
    g, a = gone_source_patterns(rows, own_td, own_url)
    s = source.lower()
    return bool(g and re.search(g, s) and not (a and re.search(a, s)))


ROSA = "rosa.theprotocol.cloud"
TWIN_ROWS = [row("rosa", ROSA, ptype="frame"),
             row("Rosa Regulator", ROSA, status="INACTIVE", reason="discovered twin of the frame row", ptype="discovered")]


@pytest.mark.parametrize("source", [f"spiffe://{ROSA}/registry/rosa-regulator", f"spiffe://{ROSA}/registry/rosa",
                                    f"spiffe://{ROSA}/service/registry"])
def test_an_inactive_twin_hides_nothing_of_a_network_that_is_up(source):
    assert not gone(TWIN_ROWS, source), source


def test_a_twin_at_another_address_is_still_the_same_network():
    rows = [row("rosa", ROSA, ptype="frame"),
            row("Rosa Regulator", ROSA, status="INACTIVE", reason="discovered twin of the frame row", ptype="discovered",
                url="https://rosa-other.example.org")]
    assert not gone(rows, f"spiffe://{ROSA}/registry/rosa-regulator")


def test_a_free_sentence_as_the_reason_is_a_reason():
    rows = [row("sbx-mesh", "mesh.example.org", status="INACTIVE", reason="85-NS mesh down")]
    for source in ("spiffe://mesh.example.org/registry/sbx-mesh", "spiffe://mesh.example.org/service/registry",
                   "SPIFFE://MESH.example.org/Registry/sbx-mesh"):
        assert gone(rows, source), source


def test_a_missed_sync_is_no_reason_and_neither_is_no_row_at_all():
    rows = [row("quiet", "quiet.example.org", status="INACTIVE", reason=None),
            row("blank", "blank.example.org", status="INACTIVE", reason="   ")]
    for source in ("spiffe://quiet.example.org/registry/quiet", "spiffe://blank.example.org/service/registry",
                   "spiffe://nobody.example.org/registry/nobody", "spiffe://eu.theprotocol.cloud/service/registry",
                   "https://somewhere.example.org/cards", ""):
        assert not gone(rows, source), source


def test_a_partner_network_whose_treaty_was_ended_is_gone():
    rows = [row("partner-net", "partner.example.org", status="INACTIVE", reason="partner_severed", ptype="partner")]
    assert gone(rows, "spiffe://partner.example.org/registry/partner-net")
    assert gone(rows, "spiffe://partner.example.org/service/registry")


BETA = "sbx-beta.example.org"


def test_an_operator_that_is_gone_takes_only_its_own_cards():
    rows = [row("sbx-beta", BETA, ptype="frame", url="https://sbx-beta.example.org"),
            row("sbxbetaop", BETA, status="INACTIVE", reason="operator removed", ptype="cloud_operator",
                url="https://sbxbetaop.example.org", spiffe=f"spiffe://{BETA}/operator/sbxbetaop/registry")]
    assert gone(rows, f"spiffe://{BETA}/operator/sbxbetaop/registry")
    assert gone(rows, f"spiffe://{BETA}/registry/sbxbetaop")
    for source in (f"spiffe://{BETA}/registry/sbx-beta", f"spiffe://{BETA}/service/registry",
                   f"spiffe://{BETA}/operator/sbxbetaop2/registry", f"spiffe://{BETA}/operator/sbxbeta/registry"):
        assert not gone(rows, source), source


def test_an_operator_of_our_own_network_can_be_gone_our_own_network_never():
    rows = [row("amsterdam", OWN_TD, status="INACTIVE", reason="operator removed", ptype="cloud_operator",
                url="https://amsterdam.example.org"),
            row("old-self", OWN_TD, status="INACTIVE", reason="renamed", url="https://old.example.org")]
    assert gone(rows, f"spiffe://{OWN_TD}/operator/amsterdam/registry")
    for source in (f"spiffe://{OWN_TD}/service/registry", f"spiffe://{OWN_TD}/registry/eu", f"spiffe://{OWN_TD}/registry/old-self"):
        assert not gone(rows, source), source


def test_a_network_that_answers_at_the_same_address_under_another_domain_is_not_gone():
    rows = [row("old-name", "old.example.org", status="INACTIVE", reason="moved", url="https://net.example.org"),
            row("new-name", "new.example.org", ptype="frame", url="https://net.example.org")]
    assert not gone(rows, "spiffe://old.example.org/registry/old-name")


def test_a_row_that_names_our_own_address_says_nothing():
    rows = [row("self", "stale.example.org", status="INACTIVE", reason="x", url=OWN_URL)]
    assert gone_source_patterns(rows, OWN_TD, OWN_URL) == (None, None)


def test_under_a_gone_frame_an_operator_that_is_up_stays():
    rows = [row("far", "far.example.org", status="INACTIVE", reason="gone", ptype="frame"),
            row("farop", "far.example.org", ptype="cloud_operator", url="https://farop.example.org")]
    assert gone(rows, "spiffe://far.example.org/registry/far")
    assert not gone(rows, "spiffe://far.example.org/operator/farop/registry")
    assert not gone(rows, "spiffe://far.example.org/registry/farop")


def test_names_with_marks_are_matched_as_written_and_never_as_a_pattern():
    rows = [row("a.b (x)", "odd.example.org", status="INACTIVE", reason="gone", ptype="cloud_operator",
                url="https://odd-op.example.org")]
    assert gone(rows, "spiffe://odd.example.org/registry/a.b-(x)")
    assert not gone(rows, "spiffe://odd.example.org/registry/aXb-(x)")
    assert not gone(rows, "spiffe://oddXexample.org/registry/a.b-(x)")
