"""V0677 77-A3c: an order's live card follows its agreed test. The card carries the test from the order's copy (77-A6,
tests/test_guild_card_acceptance_v0677.py); a card is redrawn only for the event types guild_live_card.REFRESH_EVENT_TYPES names, and the
test's events (agreed, a verdict filed, not measured) are order events outside the Guild's lifecycle list, so they are named there too.
RED before: no TEST_EVENT_TYPES, and a verdict left the card at its last lifecycle state."""
from __future__ import annotations

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import guild_live_card as glc


def test_the_test_events_redraw_the_card_and_their_names_are_the_services():
    assert {acc.AGREED_EVENT, acc.VERDICT_EVENT, acc.NOT_MEASURED_EVENT} == set(glc.TEST_EVENT_TYPES)
    assert glc.TEST_EVENT_TYPES <= glc.REFRESH_EVENT_TYPES
