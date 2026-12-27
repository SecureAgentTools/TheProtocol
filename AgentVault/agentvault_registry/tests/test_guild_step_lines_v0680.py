"""V0680 80-LW (order gwo_0162c5388ae6da506d44c0bc): which events post a step line, and the line's words. The lines themselves, the waits
they wake and the cross-registry copy are pinned on a real Postgres (test_guild_step_lines_v0680_db.py).

  * refresh_soon asks for a step line after the four steps that hand the order to someone (awarded, submitted, settled, disputed) and
    after nothing else (a bid, a verification, a test's verdict refresh the card only);
  * step_of: the reaper's own dispute hands the order to nobody; a split settlement says so; any other event is no step;
  * step_line: the order's title, its new state, who must act (only when that person sits in the room), and the order; a long title
    is cut, whitespace folded.
RED before: guild_live_card has no STEP_EVENTS, step_of, step_line or post_step.
"""
from __future__ import annotations

import pytest

from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import guild_live_card as glc


@pytest.mark.parametrize("etype, steps", [("awarded", 1), ("submitted", 1), ("settled", 1), ("disputed", 1),
                                           ("bid", 0), ("verified", 0), ("posted", 0), ("test_verdict", 0), ("cancelled", 0)])
def test_refresh_soon_asks_for_a_step_line_after_the_four_steps_only(monkeypatch, etype, steps):
    asked = []

    def spawn(coro, what=None):
        asked.append(what)
        coro.close()
    monkeypatch.setattr(cs, "spawn", spawn)
    glc.refresh_soon("gwo_x", 3, etype)
    assert len([w for w in asked if w and "step line" in w]) == steps
    assert len([w for w in asked if w and "room card" in w]) == 1           # V0689: every event asks for the card


def test_step_of_names_whom_each_step_hands_the_order_to():
    assert glc.step_of("awarded", "did:p", {}) == ("awarded", "worker")
    assert glc.step_of("submitted", "did:w", {}) == ("handed in", "poster")
    assert glc.step_of("settled", "did:p", {"payout": "1"}) == ("paid", "worker")
    assert glc.step_of("settled", "did:p", {"resolution": "split"}) == ("settled, the escrow split", "worker")
    assert glc.step_of("disputed", "did:p", {"reason": "rejected"}) == ("rejected", "worker")
    assert glc.step_of("disputed", "reaper", {"reason": "verify_timeout"}) is None
    assert glc.step_of("bid", "did:w", {}) is None


def test_step_line_says_the_title_the_state_and_who_must_act():
    assert glc.step_line("Fix  the\nwait", "awarded", "gwo_1", "session-code-sz") == \
        "Fix the wait: awarded. @session-code-sz to act. (gwo_1)"
    assert glc.step_line("Fix the wait", "paid", "gwo_1", None) == "Fix the wait: paid. (gwo_1)"
    long = glc.step_line("x" * 300, "awarded", "gwo_1", None)
    assert long.startswith("x" * (glc.STEP_TITLE_MAX - 3) + "...: awarded.")
    assert glc.step_client_ref("gwo_1", 7) == "gstep-gwo_1-7"
