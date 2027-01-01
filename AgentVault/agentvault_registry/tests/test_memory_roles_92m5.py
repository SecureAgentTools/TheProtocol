"""V0692 92-M5: the check of a version's roles and what asks for more (services/agent_roles), without a database."""
from __future__ import annotations

import pytest

from agentvault_registry.services import agent_roles as ar
from agentvault_registry.services.export_import_service import ExportImportService

ROLE = {"for": "writes", "text": " You write. ", "model": "medium", "effort": "medium", "brief": 8000, "tools": ["memory", "chat"],
        "lanes": ["catalogue", "atlas/researcher"], "boards": ["work room"]}


def test_a_role_is_kept_trimmed_with_only_what_was_given():
    assert ar.check_role("writer", ROLE) == {**ROLE, "text": "You write."}
    assert ar.check_role("writer", {"text": "x", "model": "", "tools": []}) == {"text": "x"}


@pytest.mark.parametrize("name,definition,says", [
    ("Writer", ROLE, "no role's name"),
    ("writer", {**ROLE, "modle": "small"}, "no field 'modle'"),
    ("writer", {**ROLE, "text": "  "}, "needs a text"),
    ("writer", {**ROLE, "model": "opus"}, "unknown model 'opus'"),
    ("writer", {**ROLE, "effort": "huge"}, "unknown effort"),
    ("writer", {**ROLE, "brief": 5000}, "a brief is 3000, 8000, 20000"),
    ("writer", {**ROLE, "text": "a " * 2500}, "at most 4800"),
    ("writer", {**ROLE, "lanes": ["lane_" + "0" * 24]}, "is not a lane's name"),
    ("writer", {**ROLE, "boards": ["0f0f0f0f-0f0f-0f0f-0f0f-0f0f0f0f0f0f"]}, "is not a room's name"),
    ("writer", {**ROLE, "tools": "memory"}, "a list of at most"),
    ("writer", {**ROLE, "text": "write to boss@example.org"}, "a mail address"),
])
def test_a_role_that_cannot_be_kept_is_refused_in_words(name, definition, says):
    with pytest.raises(ar.RoleError, match=says):
        ar.check_role(name, definition)


def test_at_most_eight_roles():
    ar.check_roles({f"r{n}": {"text": "x"} for n in range(8)})
    with pytest.raises(ar.RoleError, match="at most 8"):
        ar.check_roles({f"r{n}": {"text": "x"} for n in range(9)})


@pytest.mark.parametrize("change,more", [
    ({}, False),
    ({"text": "another text", "for": "another line"}, False),
    ({"lanes": ["catalogue"]}, False),
    ({"model": "small"}, False),
    ({"effort": "low"}, False),
    ({"brief": 3000}, False),
    ({"lanes": ["catalogue", "atlas/researcher", "house"]}, True),
    ({"tools": ["memory", "chat", "wallet"]}, True),
    ({"boards": ["work room", "money"]}, True),
    ({"model": "large"}, True),
    ({"effort": "high"}, True),
    ({"brief": 20000}, True),
])
def test_what_asks_for_more_than_before(change, more):
    assert bool(ar.asks_more(ROLE, {**ROLE, **change})) is more


def test_a_model_left_out_or_newly_set_asks_for_more():
    bare = {k: v for k, v in ROLE.items() if k != "model"}
    assert ar.asks_more(ROLE, bare) and ar.asks_more(bare, ROLE)
    assert ar.asks_more(None, ROLE) == "a new role"


def test_a_role_named_as_a_secret_field_stays_in_an_export():
    configuration = {"artifacts": {"roles": {"secretary": {"text": "x"}, "tokens": {"text": "y"}}, "api_key": "k"},
                     "metadata": {"secret": "s"}}
    assert ExportImportService()._sanitize_configuration(configuration) == {
        "artifacts": {"roles": {"secretary": {"text": "x"}, "tokens": {"text": "y"}}}, "metadata": {}}
