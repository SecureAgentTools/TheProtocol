"""V0689: the federation row `fx_route_refund_claim_matches_the_money` judges a route by what its event SAYS.

A route written with status "dead_letter" (the conversion happened, the last step did not answer) claims no refund, under
whichever of the two event names: it must have no refund leg of its own and a dead letter at one of the two registries. The
other two claims are judged as before. The transfer windows go to the newest routes first, and what was not judged is counted.

The row runs here against a stand-in event store, transfer export and dead-letter lists; each claim has a control that fails.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_fx_route_refund_truthfulness as R

T0 = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)        # after the fix the row scores from


def _iso(t: datetime) -> str:
    return t.isoformat()


def _rid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _event(n: int, at: datetime, status: str) -> dict:
    return {"timestamp": _iso(at), "data": {"route_id": _rid(n), "status": status}}


def _transfer(at: datetime, memo: str = "filler") -> dict:
    return {"id": f"{_iso(at)} {memo}", "timestamp": _iso(at), "data": {"memo": memo}}


def _leg(n: int, at: datetime, leg: str = "refund") -> dict:
    return _transfer(at, f"fxroute:{_rid(n)}:{leg}")


def _letter(n: int, at: datetime) -> dict:
    return {"route_id": _rid(n), "created_at": _iso(at)}


class _World:
    def __init__(self):
        self.events = {"FxRouteRefunded": [], "FxRouteStranded": [], "FxRouteDeadLettered": []}
        self.transfers = [_transfer(T0 - timedelta(days=1))]        # the newest page reaches back before every route
        self.letters = {"sandbox-A-admin": [], "sandbox-B-admin": []}
        self.letter_reads = []

    async def events_of_type(self, rig, etype, limit=60, label="sandbox-A-admin"):
        if etype == "TokensTransferred":
            return sorted(self.transfers, key=R._ts, reverse=True)[:limit]
        got = self.events.get(etype, [])
        return None if got is None else sorted(got, key=R._ts, reverse=True)[:limit]

    async def call(self, rig, label, tool, args):
        query = parse_qs(urlsplit(args["path"]).query)
        since = R._when(unquote(query["since"][0]))
        rows = sorted((x for x in self.transfers if R._when(R._ts(x)) > since), key=R._ts)[: int(query["limit"][0])]
        return {"response": rows}, None

    async def rest(self, rig, method, endpoint, *, label="sandbox-A-admin", body=None, jwt=None, params=None):
        assert (method, endpoint, params) == ("GET", R._LETTERS_PATH, {"status": "all", "limit": 200})
        self.letter_reads.append(label)
        rows = self.letters[label]
        if rows is None:
            return 403, {"detail": "no right"}
        return 200, {"rows": sorted(rows, key=lambda r: r["created_at"], reverse=True)[:200]}


class _Rig:
    async def assert_within(self, budget_sec, predicate, description, capture_state=None):
        ok = await predicate()
        return SimpleNamespace(passed=ok, state=capture_state())


@pytest.fixture()
def world(monkeypatch):
    w = _World()
    monkeypatch.setattr(R, "_events_of_type", w.events_of_type)
    monkeypatch.setattr(R, "_call", w.call)
    monkeypatch.setattr(R, "_rest", w.rest)
    return w


def _run():
    return asyncio.new_event_loop().run_until_complete(R.test_fx_refund_claim_matches_the_money(_Rig()))


@pytest.mark.parametrize("name", ["FxRouteRefunded", "FxRouteDeadLettered"])
def test_a_dead_lettered_route_with_its_letter_passes_under_both_names(world, name):
    world.events[name] = [_event(1, T0, "dead_letter")]
    world.letters["sandbox-A-admin"] = [_letter(1, T0)]
    res = _run()
    assert res.passed, res.state
    assert (res.state["dead_lettered_seen"], res.state["refunded_seen"], res.state["judged"]) == (1, 0, 1)
    assert res.state["routes_not_judged"] == 0


def test_the_letter_may_stand_on_the_other_registry(world):
    world.events["FxRouteRefunded"] = [_event(1, T0, "dead_letter")]
    world.letters["sandbox-B-admin"] = [_letter(1, T0)]
    res = _run()
    assert res.passed and res.state["judged"] == 1, res.state


def test_CONTROL_a_dead_lettered_route_with_no_letter_anywhere_fails(world):
    world.events["FxRouteRefunded"] = [_event(1, T0, "dead_letter")]
    world.letters["sandbox-A-admin"] = [_letter(2, T0)]
    res = _run()
    assert res.passed is False
    assert res.state["dead_letter_claim_not_met"] == [f"{_rid(1)} has no dead letter at either registry"]


def test_CONTROL_a_dead_lettered_route_that_was_also_refunded_fails_and_the_keepers_leg_does_not(world):
    world.events["FxRouteRefunded"] = [_event(1, T0, "dead_letter")]
    world.letters["sandbox-A-admin"] = [_letter(1, T0)]
    world.transfers.append(_leg(1, T0 + timedelta(seconds=5)))
    res = _run()
    assert res.passed is False and res.state["dead_letter_claim_not_met"] == [f"{_rid(1)} has a refund leg of its own"]
    world.transfers[-1] = _leg(1, T0 + timedelta(hours=1), "dead-letter-refund")
    res = _run()
    assert res.passed, res.state


def test_a_route_that_claims_money_back_still_needs_its_leg_and_a_stranded_one_still_has_none(world):
    world.events["FxRouteRefunded"] = [_event(1, T0, "refunded")]
    res = _run()
    assert res.passed is False and res.state["refunded_without_a_reversal"] == [_rid(1)]
    world.events = {"FxRouteRefunded": [], "FxRouteDeadLettered": [], "FxRouteStranded": [_event(2, T0, "stranded")]}
    world.transfers.append(_leg(2, T0 + timedelta(seconds=5)))
    res = _run()
    assert res.passed is False and res.state["stranded_with_a_reversal"] == [_rid(2)]
    assert world.letter_reads == [], "no dead-lettered route, so no list is read"


def test_lists_that_cannot_be_read_are_could_not_check_and_never_a_missing_letter(world):
    world.events["FxRouteRefunded"] = [_event(1, T0, "dead_letter")]
    world.letters = {"sandbox-A-admin": None, "sandbox-B-admin": None}
    with pytest.raises(PreconditionUnmet):
        _run()
    world.letters = {"sandbox-A-admin": [], "sandbox-B-admin": None}            # the other one might hold it
    world.events["FxRouteStranded"] = [_event(2, T0, "stranded")]
    res = _run()
    assert res.passed, res.state
    assert (res.state["letter_could_not_be_said"], res.state["routes_not_judged"], res.state["judged"]) == (1, 1, 1)
    assert res.state["letter_lists_unreadable"] == ["sandbox-B-admin"]


def test_a_full_page_says_nothing_about_a_route_older_than_it(world):
    newer = [_letter(100 + i, T0 + timedelta(hours=1, seconds=i)) for i in range(200)]
    world.letters["sandbox-A-admin"] = newer
    world.events["FxRouteRefunded"] = [_event(1, T0, "dead_letter")]
    world.events["FxRouteStranded"] = [_event(2, T0, "stranded")]
    res = _run()
    assert res.passed and res.state["letter_could_not_be_said"] == 1, res.state
    world.events["FxRouteRefunded"] = [_event(1, T0 + timedelta(hours=2), "dead_letter")]      # inside what the page shows
    res = _run()
    assert res.passed is False, res.state


def test_an_unreadable_store_for_the_new_name_is_not_an_empty_one(world):
    world.events["FxRouteRefunded"] = [_event(1, T0, "dead_letter")]
    world.events["FxRouteDeadLettered"] = None
    with pytest.raises(PreconditionUnmet):
        _run()


def test_the_windows_go_to_the_newest_routes_first_and_the_rest_is_counted(world, monkeypatch):
    """Twelve routes, a day apart, none on the newest page; eight windows. The newest must be judged: it has no leg."""
    monkeypatch.setattr(R, "_TRANSFER_PAGE", 3)
    monkeypatch.setattr(R, "_WINDOW_LIMIT", 3)
    world.transfers = []
    for n in range(12):
        at = T0 + timedelta(days=n)
        world.events["FxRouteRefunded"].append(_event(n, at, "refunded"))
        middle = _transfer(at, "filler") if n == 11 else _leg(n, at)
        world.transfers += [_transfer(at - timedelta(seconds=1)), middle, _transfer(at + timedelta(seconds=200))]
    world.transfers += [_transfer(T0 + timedelta(days=40, seconds=i)) for i in range(3)]
    res = _run()
    assert res.passed is False and res.state["refunded_without_a_reversal"] == [_rid(11)], res.state
    assert (res.state["route_windows_read"], res.state["judged"], res.state["routes_not_judged"]) == (8, 8, 4)


def test_the_dead_letters_are_read_from_a_route_the_registry_has():
    """90-MV: the flow's read of the dead letters is a GET route of the registry's TEG router (mounted under /api/v1), with
    the status and limit it asks within the route's own query."""
    from agentvault_registry.routers import teg_integration as ti
    gets = {r.path: r for r in ti.router.routes if "GET" in getattr(r, "methods", ())}
    assert R._LETTERS_PATH.startswith("/api/v1/"), R._LETTERS_PATH
    route = gets.get(R._LETTERS_PATH[len("/api/v1"):])
    assert route is not None, (R._LETTERS_PATH, sorted(p for p in gets if "dead" in p))
    query = {q.alias or q.name: q for q in route.dependant.query_params}
    assert {"status", "limit"} <= set(query), sorted(query)
    bound = next((m.le for m in query["limit"].field_info.metadata if getattr(m, "le", None) is not None), None)
    assert bound is not None and R._LETTER_PAGE <= bound, (R._LETTER_PAGE, bound)
