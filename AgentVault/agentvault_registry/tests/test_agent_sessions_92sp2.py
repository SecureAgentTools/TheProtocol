"""V0692 92-SP2: the form of a session, without a database: what it takes and what it refuses, and where the two calls stand."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentvault_registry.routers import agent_sessions as routes
from agentvault_registry.security import get_current_agent, get_current_developer


def _form(**kw):
    return {"state": "works", "since": "2026-12-30T08:00:00Z", "keeper": {"next": 60}, **kw}


FULL = _form(opened="2026-12-30T07:00:00Z", hand=False, by="owner", held=None, memory=123000, mark=180000, helpers=[1, 3],
             used=[10, 20, 30, 40], weighed=[10, 25.5, 1.5, 200], helpers_used=[0, 0, 0, 0], helpers_weighed=[0, 0, 0, 0],
             calls=[{"n": 7, "at": "2026-12-30T08:00:00Z", "by": "did:theprotocol:here:worker"}],
             keeper={"next": 60, "windows": {"week": {"percent": 82.4, "resets": "2027-01-01T14:00:00Z"},
                                             "five_hours": {"percent": 40, "resets": None}},
                     "measured": "2026-12-30T07:55:00Z", "exact": False, "stop": 90, "ended": False})


def test_the_whole_form_and_the_smallest_one_are_taken():
    routes.SessionFormIn(**FULL)
    small = routes.SessionFormIn(**_form())
    assert small.helpers == [0, 0] and small.used is None and small.calls == []


@pytest.mark.parametrize("change", [
    {"title": "fix the sign-in"},                        # no field for a text
    {"state": "stopped"},
    {"since": "2026-12-30T08:00:00"},                    # no time zone
    {"by": "Ada Lovelace"},                              # a guest is "other", never a name
    {"held": "the folder /srv/work is busy"},
    {"memory": "123000"},
    {"memory": -1},
    {"used": [1, 2, 3]},
    {"used": [1, 2, 3, "4"]},
    {"weighed": [1, 2, 3, float("inf")]},
    {"hand": "yes"},
    {"helpers": [1]},
    {"calls": [{"n": 1, "at": "2026-12-30T08:00:00Z", "by": "owner", "line": "please look"}]},
    {"calls": [{"n": 1, "at": "2026-12-30T08:00:00Z", "by": None}]},
    {"calls": [{"n": i + 1, "at": "2026-12-30T08:00:00Z", "by": "owner"} for i in range(51)]},
    {"keeper": {"next": 1}},
    {"keeper": {"next": 60, "model": "large"}},
    {"keeper": {"next": 60, "windows": {"month": {"percent": 1}}}},
    {"keeper": {}},
])
def test_a_field_or_a_word_outside_the_table_is_refused(change):
    with pytest.raises(ValidationError):
        routes.SessionFormIn(**_form(**change))


def test_the_form_is_an_agents_call_and_the_read_a_signed_in_owners():
    (report,) = [r for r in routes.router.routes if "PUT" in r.methods]
    (mine,) = [r for r in routes.router.routes if "GET" in r.methods]
    assert get_current_agent in [d.call for d in report.dependant.dependencies]
    assert get_current_developer in [d.call for d in mine.dependant.dependencies]


def test_no_other_route_of_the_app_takes_their_addresses():
    from agentvault_registry.core.auth_tiers import api_routes
    from agentvault_registry.main import app
    every = list(api_routes(app))
    for method, path, handler in (("PUT", "/api/v1/agents/me/sessions/writer", routes.report),
                                  ("GET", "/api/v1/agents/mine/sessions", routes.mine)):
        first = next(r for r in every if method in r.methods and r.path_regex.match(path))
        assert first.endpoint is handler, (path, first.path, first.endpoint)
