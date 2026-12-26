"""V0680 80-PT (order gwo_8e3e51c54934c369b54777c4): a peer is known by its trust domain, not by the name a row happens to carry.

Measured on Sandbox Gallery, 2026-11-29: its federation row for Sandbox Alpha is `sbx-alpha` (the federate step's slug), Alpha's cards
say `Sandbox Alpha`, and the fan-out inserted a card-named twin. The Guild's home check refused Alpha's bid while the twin was active;
with it inactive, the transfer's receiver lookup found no Sandbox Alpha and discover counted 57 foreign cards of 3261.

The rule (services/peer_identity), pinned here on row-shaped objects (the real readers on a real Postgres: the _db file):
  * a slug-named frame row and its card-named twin are one peer; the twin stands for the frame row;
  * a card's source finds the frame whatever its row is named: the frame's service identity, or /registry/<its card name>;
  * an operator is its own row, and an unknown name is never taken for the frame;
  * a different trust domain under the same name is not matched, and a card cached under another trust domain names nothing;
  * the fan-out's entry carrying a frame's own card is that trust domain's frame row (one only, never guessed between two);
  * the currency map answers to the card name, and drops a name two peers answer to;
  * the readers ask this module (their sources).
RED before: services/peer_identity did not exist, and each reader matched names.
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace as NS

import pytest

from agentvault_registry.services import peer_identity as pid

A_TD, B_TD, X_TD = "sandbox-a.test", "sandbox-b.test", "elsewhere.test"


def frame_card(name, td, ccy):
    return {"identity": {"registry_name": name, "trust_domain": td, "tier": "sovereign-mainframe"},
            "federation": {"is_sovereign_frame": True}, "fees": {"settlement_currency": ccy}}


def operator_card(name, td, ccy):
    return {"identity": {"registry_name": name, "trust_domain": td, "tier": "cloud-operator"},
            "federation": {"is_sovereign_frame": False}, "fees": {"settlement_currency": ccy}}


def row(rid, name, ptype, td, card=None, status="ACTIVE"):
    return NS(id=rid, name=name, status=status, peer_type=ptype, trust_domain=td, cached_registry_card=card)


def gallery(twin_status="INACTIVE", *, operator=True):
    """Sandbox Gallery's table on 2026-11-29 (ids as there), and Alpha's operator learned as a discovered row."""
    rows = [row(1, "sbx-alpha", "frame", A_TD, frame_card("Sandbox Alpha", A_TD, "SBXA")),
            row(2, "Sandbox Beta", "frame", B_TD, frame_card("Sandbox Beta", B_TD, "SBXB")),
            row(3, "sandbox-r", "discovered", None),
            row(5, "Sandbox Alpha", "discovered", A_TD, frame_card("Sandbox Alpha", A_TD, "SBXA"), status=twin_status)]
    if operator:
        rows.append(row(6, "sbxalphaop", "discovered", A_TD, operator_card("sbxalphaop", A_TD, "SBXA")))
    return rows


def _id(r):
    return getattr(r, "id", None)


@pytest.mark.parametrize("twin", ["ACTIVE", "INACTIVE"])
def test_a_slug_named_frame_row_and_its_card_named_twin_are_one_peer(twin):
    rows = gallery(twin)
    assert pid.is_frame_twin(rows[3], rows) and not pid.is_frame_twin(rows[0], rows) and not pid.is_frame_twin(rows[4], rows)
    assert _id(pid.canonical_among(rows, rows[3])) == 1
    assert pid.same_peer_among(rows, "sbx-alpha", "Sandbox Alpha") and pid.same_peer_among(rows, "SANDBOX ALPHA", "sbx-alpha")
    assert not pid.same_peer_among(rows, "sbx-alpha", "Sandbox Beta")
    assert not pid.same_peer_among(rows, "sbx-alpha", "sbxalphaop")           # an operator of the trust domain is not its frame
    assert not pid.same_peer_among(rows, "sbx-alpha", None) and not pid.same_peer_among(rows, "", "")


@pytest.mark.parametrize("twin", ["ACTIVE", "INACTIVE", None])
def test_a_cards_source_finds_the_frame_whatever_its_row_is_named(twin):
    rows = gallery(twin) if twin else [r for r in gallery() if r.id != 5]
    for source in (f"spiffe://{A_TD}/service/registry", f"spiffe://{A_TD}/registry/sandbox-alpha",
                   f"spiffe://{A_TD}/registry/Sandbox Alpha", f"spiffe://{A_TD}/registry/sbx-alpha", f"SPIFFE://{A_TD.upper()}/service/registry/"):
        assert _id(pid.peer_for_source_among(rows, source)) == 1, source
    assert _id(pid.peer_for_source_among(rows, f"spiffe://{B_TD}/registry/sandbox-beta")) == 2


def test_an_operator_is_its_own_row_and_an_unknown_name_is_never_the_frame():
    rows = gallery()
    assert _id(pid.peer_for_source_among(rows, f"spiffe://{A_TD}/registry/sbxalphaop")) == 6
    assert _id(pid.peer_for_source_among(rows, f"spiffe://{A_TD}/operator/sbxalphaop/registry")) == 6
    without = [r for r in rows if r.id != 6]
    assert pid.peer_for_source_among(without, f"spiffe://{A_TD}/registry/sbxalphaop") is None      # no row: not the frame
    assert pid.peer_for_source_among(rows, f"spiffe://{A_TD}/registry/nobody") is None
    for other in ("https://sandbox-a.test", "", None, "spiffe://agentvault.com/ns/agentvault/sa/registry-sbx-alpha",
                  f"spiffe://{A_TD}/sideways/x"):
        assert pid.peer_for_source_among(rows, other) is None, other


def test_a_different_trust_domain_under_the_same_name_is_not_matched():
    rows = gallery() + [row(7, "Elsewhere", "frame", X_TD, frame_card("Sandbox Alpha", X_TD, "XXX")),
                        # a row of Alpha's trust domain caching a card signed for another one: that card names nothing
                        row(8, "stray", "discovered", A_TD, frame_card("Rogue", X_TD, "XXX"))]
    assert _id(pid.peer_for_source_among(rows, f"spiffe://{A_TD}/registry/sandbox-alpha")) == 1
    assert _id(pid.peer_for_source_among(rows, f"spiffe://{X_TD}/registry/sandbox-alpha")) == 7
    assert pid.peer_for_source_among(rows, f"spiffe://{A_TD}/registry/rogue") is None
    assert not pid.same_peer_among(rows, "sbx-alpha", "Elsewhere")
    assert not pid.is_frame_twin(rows[-1], rows)
    # nothing of another trust domain is reached by the trust domain's name: a twin elsewhere is not Alpha's
    assert pid.peer_named_among(rows, A_TD, "elsewhere") is None


def test_the_fanout_entry_carrying_a_frames_own_card_is_that_frames_row():
    rows = [r for r in gallery() if r.id != 5]                     # before the twin: the frame row, named by the slug
    alpha = frame_card("Sandbox Alpha", A_TD, "SBXA")
    assert _id(pid.fanout_frame_row_among(rows, alpha, A_TD)) == 1
    assert _id(pid.fanout_frame_row_among(rows, alpha, None)) == 1
    assert pid.fanout_frame_row_among(rows, operator_card("sbxalphaop", A_TD, "SBXA"), A_TD) is None   # an operator's: as before
    assert pid.fanout_frame_row_among(rows, alpha, X_TD) is None                                       # the entry's td is not its card's
    assert pid.fanout_frame_row_among(rows, frame_card("Far", X_TD, "F"), X_TD) is None               # no frame row: as before
    assert pid.fanout_frame_row_among(rows, {"identity": {"registry_name": "x"}}, A_TD) is None
    two = rows + [row(9, "alpha-again", "direct_peer", A_TD)]
    assert pid.fanout_frame_row_among(two, alpha, A_TD) is None                                        # two frames: never guessed
    assert pid.fanout_frame_row_among(rows + [row(10, "old", "frame", A_TD, status="INACTIVE")], alpha, A_TD).id == 1


def test_the_currency_map_answers_to_the_card_name_and_drops_a_name_two_peers_answer_to():
    m = pid.currency_map_among(gallery())
    assert m["sbx-alpha"] == ("SBXA", A_TD) and m["sandbox alpha"] == ("SBXA", A_TD)
    assert m["sandbox beta"] == ("SBXB", B_TD) and m["sbxalphaop"] == ("SBXA", A_TD)
    assert "sandbox-r" not in m                                                  # no signed card, no currency, as before
    clash = gallery() + [row(7, "Elsewhere", "frame", X_TD, frame_card("Sandbox Alpha", X_TD, "XXX"))]
    m2 = pid.currency_map_among(clash)
    assert "sandbox alpha" not in m2 and m2["sbx-alpha"] == ("SBXA", A_TD) and m2["elsewhere"] == ("XXX", X_TD)
    # production's shape is unchanged: a row named as its card (case aside) keys the one name it always had
    eu = [row(1, "asia", "frame", "asia.test", frame_card("ASIA", "asia.test", "ACU"))]
    assert pid.currency_map_among(eu) == {"asia": ("ACU", "asia.test")}


def test_the_readers_and_the_fanout_ask_this_module():
    from agentvault_registry.background_tasks import federation_sync as fs
    from agentvault_registry.routers import agent_cards, guild, teg_integration
    from agentvault_registry.services import chat_federation
    pull = inspect.getsource(fs.FederationSyncWorker._pull_registry_cards_via_fanout)
    i, j, k = pull.index("fanout_peer_row_match("), pull.index("fanout_frame_row_id("), pull.index('peer_type="discovered"')
    assert i < j < k                                    # after the name and address match, before the insert
    for fn in (guild._caller_is, chat_federation.caller_is):
        src = inspect.getsource(fn)
        assert "same_peer(" in src and "caller == await resolve_peer_name" not in src
    rr = inspect.getsource(teg_integration._resolve_receiver_registry)
    assert rr.index("peer_name_for_source(") < rr.index("PASS 1: Exact match")
    for fn in (agent_cards._list_focused_subset, agent_cards.discover_agent_cards):
        assert "_pid_currency_map(db)" in inspect.getsource(fn)
    assert "_peer_ccy_map = await _pid_currency_map(db)" in inspect.getsource(agent_cards)
    assert "_peer_ccy_map.get(_org.lower())" in inspect.getsource(agent_cards)


def test_a_row_whose_own_card_calls_it_the_frame_is_not_the_frame_and_the_frames_own_row_decides_who_its_twin_is():
    """The twin is what the frame's own row says it is (its name, its signed card's registry name). A registry that publishes a card calling itself the
    trust domain's frame, under a name the frame does not answer to, is itself: it does not stand for the frame, and it is not one with it."""
    rows = gallery()
    liar = row(9, "liarop", "discovered", A_TD, frame_card("liarop", A_TD, "SBXA"))        # an operator of the trust domain that claims to be the frame
    rows = rows + [liar]
    assert not pid.is_frame_twin(liar, rows)
    assert _id(pid.canonical_among(rows, liar)) == 9                                       # the old rule made this row the frame row
    assert not pid.same_peer_among(rows, "sbx-alpha", "liarop")
    assert _id(pid.canonical_among(rows, rows[3])) == 1                                   # the real twin, by the name the frame's own card bears
    # the card the twin itself caches is nobody's word: the same twin with an operator's card, or with none, is the frame's twin all the same
    for card in (operator_card("Sandbox Alpha", A_TD, "SBXA"), None):
        twin = row(5, "Sandbox Alpha", "discovered", A_TD, card)
        assert pid.is_frame_twin(twin, [rows[0], rows[1], twin]) and _id(pid.canonical_among([rows[0], rows[1], twin], twin)) == 1


def test_no_twin_without_one_active_frame_row_that_answers_to_its_name():
    twin = row(5, "Sandbox Alpha", "discovered", A_TD, frame_card("Sandbox Alpha", A_TD, "SBXA"))
    assert not pid.is_frame_twin(twin, [twin])                                              # no frame row: the twin stands for nobody
    frame = row(1, "sbx-alpha", "frame", A_TD, frame_card("Sandbox Alpha", A_TD, "SBXA"))
    assert pid.is_frame_twin(twin, [frame, twin])
    assert not pid.is_frame_twin(twin, [row(1, "sbx-alpha", "frame", A_TD, frame_card("Sandbox Alpha", A_TD, "SBXA"), status="INACTIVE"), twin])
    assert not pid.is_frame_twin(twin, [frame, row(2, "other-frame", "direct_peer", A_TD, frame_card("Other", A_TD, "O")), twin])   # two frames: never guessed
    assert not pid.is_frame_twin(twin, [row(1, "sbx-alpha", "frame", A_TD, frame_card("Another Name", A_TD, "SBXA")), twin])        # the frame answers to another name

