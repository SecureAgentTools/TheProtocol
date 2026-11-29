"""V0673 73-P5b: the card export's residency branch keeps the tombstone posture (design 2 section 3.4; the §DISCREFINE rule the unlisted tombstone already keeps).

The feed's branch that serves an organization's card to a peer its residency pack keeps out is built from a DID and a listing state and never reads the card: no name, no description, no
card data. The test slices the real function's source (as test_listing_propagation does for the unlisted branch) and pins what the branch may not touch, that it comes BEFORE the
unlisted branch and the dark-sync carry (so a puller that asked for the card in full is still not given it), and that the read is guarded by the frame's switch.
"""
import inspect

from agentvault_registry.routers import federation_sync


def _src():
    return inspect.getsource(federation_sync.get_agent_cards_for_sync)


def test_the_residency_branch_never_reads_the_cards_content():
    src = _src()
    start = src.index("        if _withheld:\n")
    branch = src[start:src.index("        if _listing_mode != \"off\" and bool(getattr(card, \"unlisted\", False)) and not _carry_unlisted:", start)]
    for leaked in ("card.name", "card.description", "export_card_data", "card.card_data"):
        assert leaked not in branch, f"the residency branch reads {leaked}"
    assert "name=_lp.TOMBSTONE_NAME" in branch and "description=None" in branch and "is_active=False" in branch and "updated_at=_lp.TOMBSTONE_EPOCH" in branch
    assert branch.rstrip().endswith("continue"), "a withheld card never falls through to the full export"


def test_it_comes_before_the_unlisted_branch_and_the_dark_sync_carry_and_only_native_cards_are_asked():
    src = _src()
    assert src.index("_res_hit = None") < src.index("        if _withheld:\n") < src.index("# Ensure DID is included in card_data for federation peers")
    assert "if _res_orgs and not card_source and card.agent_did:" in src, "a relayed card is its origin's, never this registry's to withhold"


def test_the_residency_read_is_guarded_by_the_frames_switch_and_fails_closed_only_under_enforce():
    src = _src()
    assert "if _pk.active():" in src and "if _pk.enforcing():" in src
    assert 'status_code=503, detail="the organizations\' compliance packs could not be read, so no card was exported' in src
