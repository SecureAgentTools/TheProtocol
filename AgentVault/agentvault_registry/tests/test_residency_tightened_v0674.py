"""V0674 74-RT: services/pack_rules.residency_tightened, the one rule that decides whether a pack write makes an organization's residency, as it ACTS
(enforced rules only), refuse a region it allowed before; the pack write then touches the organization's native cards (test_residency_touch_v0674_db).
"""
from __future__ import annotations

import pytest

from agentvault_registry.services import pack_rules as pr


def s(*packs):
    """Settings with one pack per (regions, mode)."""
    return {"compliance_packs": {f"p{i}": {"data_residency": {"regions": list(r), "mode": m}} for i, (r, m) in enumerate(packs)}}


NONE = {}


@pytest.mark.parametrize("before, after, tightened", [
    (NONE, s((["de"], "enforce")), True),                                    # starts to apply
    (s((["de"], "shadow")), s((["de"], "enforce")), True),                   # shadow to enforce
    (s((["de", "be"], "enforce")), s((["de"], "enforce")), True),            # a region removed
    (s((["de"], "enforce")), s((["de-by"], "enforce")), True),               # narrowed to a subdivision
    (s((["de"], "enforce")), s((["de"], "enforce"), (["de", "fr"], "enforce")), False),   # a second pack that allows everything the first does
    (s((["de"], "enforce")), s((["de"], "enforce"), (["fr"], "enforce")), True),          # a second pack that refuses de: nothing is allowed now
    (s((["de"], "enforce")), s((["de", "be"], "enforce")), False),           # widened
    (s((["de-by"], "enforce")), s((["de"], "enforce")), False),              # widened from a subdivision to its country
    (s((["de"], "enforce")), NONE, False),                                   # removed: everything is allowed
    (s((["de"], "enforce")), s((["de"], "shadow")), False),                  # to shadow: it acts on nothing
    (s((["de"], "shadow")), s((["fr"], "shadow")), False),                   # shadow only
    (s((["de"], "enforce")), s((["de"], "enforce")), False),                 # the same
])
def test_what_tightens(before, after, tightened, monkeypatch):
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    assert pr.residency_tightened(before, after) is tightened


@pytest.mark.parametrize("frame", ["off", "shadow"])
def test_the_frames_off_or_shadow_acts_on_nothing_so_nothing_tightens(frame):
    assert pr.residency_tightened(NONE, s((["de"], "enforce")), frame=frame) is False
