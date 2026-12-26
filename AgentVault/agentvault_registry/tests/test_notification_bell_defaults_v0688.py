"""V0688 87-FU: what is pushed to a phone or a browser by default also stands in the console's bell by default.

38 of 126 kinds of notice were on by default for a phone or a browser and not for the bell, so a person with neither heard nothing (an award, a bid, a
payment, a contract offered, a dispute against you, a new API key). Now a kind with a push default has the bell by default; a kind that names the bell
itself, on or off, keeps its word; what a person saved stays; mail is not touched.
"""
from __future__ import annotations

from agentvault_registry.services import notification_catalog as nc
from agentvault_registry.services.notification_catalog import CATALOG, NotificationType, PUSH_CHANNELS


def test_every_kind_with_a_push_default_has_the_bell_by_default_unless_it_names_it():
    for t in CATALOG:
        if any(t.default_enabled.get(c) for c in PUSH_CHANNELS):
            assert "inapp" in t.default_enabled, t.key


def test_a_kind_that_says_the_bell_is_off_keeps_its_word():
    t = NotificationType(key="x.y", category="money", default_enabled={"push_mobile": True, "inapp": False})
    assert t.default_enabled == {"push_mobile": True, "inapp": False}


def test_a_push_default_brings_the_bell_and_nothing_else():
    t = NotificationType(key="x.y", category="money", default_enabled={"push_mobile": True})
    assert t.default_enabled == {"push_mobile": True, "inapp": True}, "no mail more than before"


def test_a_kind_with_no_push_default_is_unchanged():
    t = NotificationType(key="x.y", category="money", default_enabled={"email": True})
    assert t.default_enabled == {"email": True}
    assert NotificationType(key="x.z", category="money").default_enabled == {}


def test_the_kinds_the_gaps_named_have_the_bell():
    for key in ("security.device_enrolled", "security.2fa_changed"):
        assert nc.get_type(key).default_enabled.get("inapp") is True, key
