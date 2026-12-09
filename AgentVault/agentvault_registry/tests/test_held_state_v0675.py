"""V0675 75-WC (the lead's order gwo_bbf791d5eba097cde86290eb; the tester's finding on the final V0674 image: the certified frame's Certificates view never showed a withdrawn row, because
GET /admin/regulatory-certificates/held answered certificates in force only): the state of a held certificate, and the row the route lists for it.

A held certificate is `live`, `withdrawn` or `expired`. A withdrawal outranks the clock (a withdrawn certificate whose end has also passed reads withdrawn: that is the fact an auditor wants), and an end date that
cannot be read is never called live. The listed row carries the state and the reason the regulator gave. The rule is the console's own (`heldState`), now said by the registry too.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from agentvault_registry.services import regulatory_certificates as rc

NOW = dt.datetime(2026, 11, 25, 12, 0, tzinfo=dt.timezone.utc)


def row(*, expires=None, withdrawn=None, reason=None, payload=None):
    return SimpleNamespace(hash="h" * 64, issuer_name="Sandbox Regulator", issuer_trust_domain="sandbox-r.example", jws="a.b.c",
                           expires_at=expires if expires is not None else NOW + dt.timedelta(days=5), withdrawn_at=withdrawn, withdrawn_reason=reason,
                           payload=payload if payload is not None else {"jurisdiction": "DE", "domain": "financial", "permitted_actions": ["fiat.lane"]})


def test_a_certificate_in_force_is_live():
    assert rc.held_state(row(), NOW) == "live"


def test_a_certificate_past_its_end_is_expired():
    assert rc.held_state(row(expires=NOW - dt.timedelta(seconds=1)), NOW) == "expired"


def test_a_withdrawn_certificate_is_withdrawn_whether_or_not_its_end_has_passed():
    assert rc.held_state(row(withdrawn=NOW - dt.timedelta(days=1)), NOW) == "withdrawn"
    assert rc.held_state(row(expires=NOW - dt.timedelta(days=9), withdrawn=NOW - dt.timedelta(days=10)), NOW) == "withdrawn"   # the clock does not outrank the withdrawal


def test_an_end_date_that_cannot_be_read_is_never_called_live():
    assert rc.held_state(row(expires="not a date"), NOW) == "expired"
    assert rc.held_state(SimpleNamespace(withdrawn_at=None, expires_at=None), NOW) == "expired"


def test_the_listed_row_carries_its_state_and_the_regulators_reason():
    v = rc.held_view(row(withdrawn=NOW - dt.timedelta(days=1), reason="Withdrawn at the end of the walk."))
    assert v["state"] == "withdrawn" and v["withdrawn_reason"] == "Withdrawn at the end of the walk." and v["withdrawn_at"]
    # held_view reads the wall clock (it takes no `now`), so the live row's end counts from it: a fixed NOW + 5 days aged out at
    # 2026-11-30 12:00Z and failed every CI run after
    live = rc.held_view(row(expires=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5)))
    assert live["state"] == "live" and live["withdrawn_at"] is None and live["withdrawn_reason"] is None
    assert {"hash", "regulator", "jurisdiction", "domain", "permitted_actions", "expires_at", "co_hosted", "demonstration", "warning"} <= set(live)   # what the console already reads stays


def test_the_cover_and_the_card_keep_reading_live_only():
    """The change must not widen what the registry ACCEPTS: the cover check and the card read live_held, never the full list."""
    import inspect
    from agentvault_registry.services import regulatory_auth
    src = inspect.getsource(regulatory_auth.certificate_cover)
    # V0679 79-OPC: both read live_held_naming_this, live_held narrowed to the certificates whose subject is this registry
    assert "rc.live_held_naming_this(db)" in src and "all_held" not in src
    # V0679 79-JS: the card's certificates and its regulators read one helper, card_held, which reads live_held_naming_this
    card = inspect.getsource(rc.card_held)
    assert "live_held_naming_this(db)" in card and "all_held" not in card
    assert "await card_held(db)" in inspect.getsource(rc.card_certificates)
    assert "await card_held(db)" in inspect.getsource(rc.card_regulators)
    narrowed = inspect.getsource(rc.live_held_naming_this)
    assert "await live_held(db)" in narrowed and "all_held" not in narrowed
