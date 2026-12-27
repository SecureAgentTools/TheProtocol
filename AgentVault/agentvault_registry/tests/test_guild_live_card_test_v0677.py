"""V0677 77-A3c: an order's live card follows its agreed test. The card carries the test from the order's copy (77-A6,
tests/test_guild_card_acceptance_v0677.py), and the test's events (agreed, a verdict filed, not measured), which are order events
outside the Guild's lifecycle list, redraw it: since V0689 every event of an order does."""
from __future__ import annotations

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import guild_live_card as glc


def test_the_test_events_redraw_the_card(monkeypatch):
    asked = []

    def spawn(coro, *, what=""):
        asked.append(what)
        coro.close()

    monkeypatch.setattr(cs, "spawn", spawn)
    for etype in (acc.AGREED_EVENT, acc.VERDICT_EVENT, acc.NOT_MEASURED_EVENT):
        asked.clear()
        glc.refresh_soon("gwo_1", 2, etype)
        assert any("room card" in w for w in asked), etype
