"""V0681 80-F2 (order gwo_04aab06be9d3a1446055510f), auditor 3: the name a listed audit grant gives its grantor and its scope is the first
candidate that is a name: a display name, else the account's name, and never an e-mail address (an address never leaves in an answer, and one
typed as a name is not a name). RED before: the function did not exist.
"""
from __future__ import annotations

from agentvault_registry.services.audit_grants import _public_name


def test_a_display_name_comes_first():
    assert _public_name("Ada", "solo account") == "Ada"


def test_the_account_name_stands_in_for_a_missing_display_name():
    assert _public_name(None, "svc-tours (Sandbox Gallery)") == "svc-tours (Sandbox Gallery)"
    assert _public_name("   ", "Iris (demo)") == "Iris (demo)"


def test_an_email_address_is_never_a_name():
    assert _public_name("ada@example.org", None) is None
    assert _public_name("ada@example.org", "Ada") == "Ada"


def test_nobody_named_reads_none():
    assert _public_name(None, "") is None
