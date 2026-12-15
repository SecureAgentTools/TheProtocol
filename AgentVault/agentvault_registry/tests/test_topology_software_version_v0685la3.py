"""V0685 85-LA3 (gwo_4e2d65a618aeb2f88bc29d77; design 5.5, C53): the public topology rows carry the software version.

The globe's hover card said "Software not published" for every registry nobody had clicked, because the version reached the
console only with a full card fetch, while the registry's own signed card publishes it (identity.software_version). Each row
now carries `software_version`, from a card whose signature verified only, in the tier rows (services/topology_facts.card_facts)
and in the flat list (the peers' slice and this registry's own). An unverified, missing or odd value yields None, never a guess.
RED on the previous tip: no `software_version` key on any row, and no `software_version` function.
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agentvault_registry.services import topology_facts as tf

MAIN = Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "main.py"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def card(version="TheProtocolReleaseV0684", **over):
    ident = {"registry_name": "asia-registry", "display_name": "ASIA", "trust_domain": "asia.theprotocol.cloud",
             "public_url": "https://asia.theprotocol.cloud", "tier": "sovereign-mainframe"}
    if version is not None:
        ident["software_version"] = version
    c = {"identity": ident, "fees": {"settlement_currency": "acu"}, "compliance": {"regulatory_certificates": []}}
    c.update(over)
    return c


def test_a_verified_cards_version_is_on_its_row_as_the_card_publishes_it():
    f = tf.card_facts(card(), name="asia-registry", verified=True, now=NOW)
    assert f["software_version"] == "TheProtocolReleaseV0684"
    # the other three facts of the row are unchanged by it
    assert f["display_name"] == "ASIA" and f["unit"] == "ACU" and f["regulated_by"] == []


def test_an_unverified_or_missing_card_has_no_version():
    assert tf.card_facts(card(), name="a", verified=False, now=NOW)["software_version"] is None
    assert tf.card_facts(None, name="a", verified=True, now=NOW)["software_version"] is None
    assert tf.software_version(card(), verified=False) is None
    assert tf.software_version(None, verified=True) is None
    assert tf.software_version("not a card", verified=True) is None


@pytest.mark.parametrize("odd", [None, "", "   ", 684, ["V0684"], {"v": "V0684"}, "V" * 65, "V0684\nV0000", "V0684\x00"])
def test_a_value_that_is_not_a_short_printable_string_is_no_version(odd):
    assert tf.software_version(card(version=odd), verified=True) is None


def test_a_version_with_edge_spaces_is_trimmed_and_the_longest_allowed_is_kept():
    assert tf.software_version(card(version="  V0684  "), verified=True) == "V0684"
    assert tf.software_version(card(version="V" * 64), verified=True) == "V" * 64


def test_a_card_with_no_identity_has_no_version():
    assert tf.software_version({"fees": {}}, verified=True) is None
    assert tf.software_version({"identity": "x"}, verified=True) is None


def _fn(tree: ast.AST, name: str) -> ast.FunctionDef:
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_the_flat_list_carries_it_for_peers_on_their_own_signature_flag_and_for_this_registry_itself():
    """main.py's peer slice (`_rc_slice`) and this registry's own slice carry the key; the peers' only from a verified card."""
    src = MAIN.read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_topology_software_version"]
    assert len(calls) == 2, "one call for the peers' slice, one for this registry's own"
    peer = next(c for c in calls if ast.unparse(c.args[0]) == "rc")
    own = next(c for c in calls if ast.unparse(c.args[0]) == "local_card")
    assert "card_signature_verified" in ast.unparse(peer.keywords[0].value), "a peer's version rides only on a verified card"
    assert ast.unparse(own.keywords[0].value) == "True", "this registry's own card is its own statement"
    assert ast.unparse(_fn(tree, "_rc_slice")).count("software_version") >= 1
    assert "software_version as _topology_software_version" in src


def test_the_tier_rows_spread_the_card_facts_that_now_include_it():
    src = MAIN.read_text(encoding="utf-8")
    fn = _fn(ast.parse(src), "_peer_base")
    assert any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_topology_card_facts" for n in ast.walk(fn))
    assert set(tf.card_facts(card(), name="x", verified=True, now=NOW)) == {"display_name", "unit", "regulated_by", "software_version"}
