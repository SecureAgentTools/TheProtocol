"""V0685 85-LA2: GET /api/v1/agent-cards/discover?selection=landing answers the landing page's own selection: the
admin's pins the public population holds, then the rule's picks (this registry's agents, answerable and alive in the
last 24 hours, one per developer, the one with the most settled Guild orders first; V0686 86-LS: a session's agent is
taken like any other), as the whole page in that order, the same for every viewer.
/explore's request (no selection) runs the statements it ran before. The route is called with a database that records
every statement and answers the selection's two reads. RED on 43a92ea8f: the route had no selection.
"""
import asyncio
import inspect
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.routers import agent_cards as ac

A, B, C, D, E, F, Z = (f"did:theprotocol:eu.example:{x}" for x in "abcdefz")
SESSION = {"skills": [{"id": "coordinate", "tags": ["coordinate", "pilot", "session"]}]}
SERVICE = {"skills": [{"id": "weather", "tags": ["weather"]}]}


class _Result:
    def __init__(self, rows=(), scalar=None):
        self._rows, self._scalar = list(rows), scalar

    def mappings(self):
        return self

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        return 0

    def scalar_one_or_none(self):
        return self._scalar


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _DB:
    """Records (sql, params) per statement; answers the stored pins, the rule's candidates and the held pins."""

    def __init__(self, pins=None, candidates=(), held=(), facets=()):
        self.pins, self.candidates, self.held, self.facets = pins, list(candidates), list(held), list(facets)
        self.statements = []

    async def execute(self, stmt, params=None, *a, **k):
        sql = str(stmt)
        self.statements.append((sql, dict(params or {})))
        if "exchange_flags" in sql:
            return _Result(scalar=None if self.pins is None else SimpleNamespace(value=json.dumps(self.pins)))
        if "the landing selection: the rule's candidates" in sql:
            return _Result(self.candidates)
        if "the landing selection: the pins the public population holds" in sql:
            return _Result([r for r in self.held if r["agent_did"] in (params or {}).get("landing_pins", [])])
        if "full_total" in sql:   # the page statement: an empty page answers ONE row, no card, that carries the facets (its population)
            return _Result([{"agent_did": None, "full_total": None, "facets_json": [dict(f) for f in self.facets], "tags_json": []}])
        return _Result()

    def begin_nested(self):
        return _Nested()

    async def commit(self):
        pass

    async def rollback(self):
        pass


def _kwargs(**over):
    """Every query parameter at its declared default (a direct call does not resolve FastAPI's Query objects)."""
    out = {}
    for name, p in inspect.signature(ac.discover_agent_cards).parameters.items():
        if name == "db":
            continue
        out[name] = getattr(p.default, "default", None)
    out["viewer"] = None
    out.update(over)
    return out


def _discover(db, **over):
    return asyncio.run(ac.discover_agent_cards(db=db, **_kwargs(**over)))


def _one(db, marker):
    hits = [(s, p) for s, p in db.statements if marker in s]
    assert len(hits) == 1, (marker, len(hits))
    return hits[0]


def _page(db):
    return _one(db, "LIMIT :page_limit OFFSET :page_offset")


def cand(did, dev, local=True, card=None):
    return {"agent_did": did, "developer_id": dev, "is_local": local, "card_data": card or SERVICE}


@pytest.fixture
def admin_viewer(monkeypatch):
    viewer = SimpleNamespace(id=1)
    monkeypatch.setattr(ac, "admin_credential", lambda v: v is viewer)
    return viewer


def test_the_rule_reads_answerable_agents_alive_in_24_hours_of_this_registry():
    db = _DB()
    out = _discover(db, selection="landing")
    sql, params = _one(db, "the landing selection: the rule's candidates")
    assert params["answerable_only"] is True and params["active_24h"] is True
    assert "WHERE is_local AND developer_id IS NOT NULL" in sql
    assert params["landing_candidates"] == 200
    assert out["applied_filters"]["selection"] == "landing"


def test_the_page_is_the_selection_in_its_order_pins_first(admin_viewer):
    db = _DB(pins=[C, Z, A],
             held=[cand(A, 1), cand(C, 3)],     # the database's order is not the pins' order; Z is not in the population
             candidates=[cand(B, 1), cand(D, 4, card=SESSION), cand(E, 5), cand(F, 6)])
    _discover(db, selection="landing", viewer=admin_viewer)
    sql, params = _page(db)
    assert "WHERE agent_did IN" in sql
    order = [params[k] for k in sorted((k for k in params if k.startswith("landing") and k[7:].isdigit()), key=lambda k: int(k[7:]))]
    # C and A pinned in that order (A's developer then passes B over), D's session card taken like any other, E and F after it
    assert order == [C, A, D, E, F]
    assert params["landing_dids"] == order
    assert "ORDER BY CASE agent_did WHEN :landing0 THEN 0 WHEN :landing1 THEN 1" in sql


def test_the_selection_reads_as_the_public_would_for_an_admin_too(admin_viewer):
    db = _DB(pins=[A], held=[cand(A, 1)])
    _discover(db, selection="landing", viewer=admin_viewer)
    for marker in ("the landing selection: the rule's candidates", "the landing selection: the pins the public population holds",
                   "LIMIT :page_limit OFFSET :page_offset"):
        assert _one(db, marker)[1]["include_unlisted"] is False, marker
    # the control: the same viewer without the selection moderates (sees unlisted cards)
    db2 = _DB()
    _discover(db2, viewer=admin_viewer)
    assert _page(db2)[1]["include_unlisted"] is True


def test_the_selection_takes_no_filter_sort_or_offset():
    db = _DB()
    out = _discover(db, selection="landing", q="weather", tag="x", verified_only=True, origins="peer", sort="newest",
                    limit=30, offset=12, answerable_only=False)
    _sql, params = _page(db)
    assert params["q"] is None and params["tag"] is None and params["verified_only"] is False
    assert params["page_limit"] == 6 and params["page_offset"] == 0
    assert "origin_list" not in params
    assert out["applied_filters"]["q"] is None and out["applied_filters"]["limit"] == 6


def test_an_empty_selection_is_an_empty_page():
    db = _DB(pins=None, candidates=[cand(A, None), cand(B, 5, local=False)],   # no developer, a mirror: neither is taken
             facets=[{"origin": None, "count": 500, "live_24h": 3, "paid": 0}])
    out = _discover(db, selection="landing")
    sql, params = _page(db)
    assert "WHERE FALSE" in sql and "landing_dids" not in params
    assert out["items"] == [] and out["total"] == 0 and out["has_more"] is False
    assert out["facets"]["total"] == 500   # the population is still told, in the facets


def test_the_selection_is_six_at_most_or_the_smaller_page_asked():
    many = [cand(f"did:theprotocol:eu.example:r{i}", 100 + i) for i in range(10)]
    db = _DB(pins=[A, B], held=[cand(A, 1), cand(B, 2)], candidates=many)
    _discover(db, selection="landing", limit=30)   # the embedded grid's page size
    assert _page(db)[1]["landing_dids"] == [A, B] + [r["agent_did"] for r in many[:4]]
    db2 = _DB(pins=[A, B], held=[cand(A, 1), cand(B, 2)], candidates=many)
    _discover(db2, selection="landing", limit=2)
    assert _page(db2)[1]["landing_dids"] == [A, B]


def test_explore_runs_the_statements_it_ran_before():
    db = _DB(pins=[A], held=[cand(A, 1)], candidates=[cand(B, 2)])
    out = _discover(db, sort="proven")
    assert not [s for s, _p in db.statements if "landing" in s or "exchange_flags" in s]
    sql, params = _page(db)
    assert not [k for k in params if k.startswith("landing")]
    assert "agent_did IN" not in sql
    assert "selection" not in out["applied_filters"]
    assert params["page_limit"] == 30


# ---- V0686 86-LS and 86-LS2: the candidates come most settled Guild orders first ----

def test_the_candidates_statement_reads_the_workers_settled_orders_of_the_window_and_orders_by_them_first():
    from agentvault_registry.services import landing_selection as ls
    db = _DB()
    _discover(db, selection="landing")
    sql, params = _one(db, "the landing selection: the rule's candidates")
    # the count: a grouped read of the Guild's table, the worker's, settled, inside the window (the module names each piece once)
    assert ls.SETTLED_JOIN_SQL in sql and ls.SETTLED_SELECT_SQL in sql
    assert params["landing_days"] == ls.SETTLED_DAYS == 30
    # it is a LEFT JOIN: an agent with no settled work is still a candidate
    assert "LEFT JOIN (SELECT worker_did" in sql
    # the order: the count first, discover's own order between equals, and the cut at LIMIT keeps what the order kept
    order = sql[sql.rindex("ORDER BY"):]   # the statement's own: the CTE above it has its own ORDER BY
    assert order.startswith("ORDER BY settled_30d DESC, is_live DESC") or order.startswith("ORDER BY settled_30d DESC, is_bonded DESC"), order[:90]
    assert sql.index("ORDER BY settled_30d DESC") < sql.index("LIMIT :landing_candidates")
    # what the rule asked before it still asks: this registry's agents with a developer, answerable, alive in 24 hours
    assert "WHERE is_local AND developer_id IS NOT NULL" in sql
    assert params["answerable_only"] is True and params["active_24h"] is True


def test_the_proven_order_between_equals_is_discovers_own_not_a_second_copy(monkeypatch):
    # with proof scores present the candidates' order is the proven formula's, behind the count: one source for the order
    from agentvault_registry.services import track_record as tr

    async def scores(_db):
        return {A: 3.0, B: 1.0}
    monkeypatch.setattr(tr, "track_record_scores", scores)
    db = _DB()
    _discover(db, selection="landing")
    sql, params = _one(db, "the landing selection: the rule's candidates")
    assert "ORDER BY settled_30d DESC, ((CASE agent_did WHEN :prd0 THEN CAST(:prs0 AS float)" in sql
    assert params["prd0"] == A and params["prs0"] == 3.0


def test_the_selection_parameter_says_the_new_rule():
    desc = " ".join(inspect.signature(ac.discover_agent_cards).parameters["selection"].default.description.split())
    assert "settled the most Guild orders as the worker in the last 30 days" in desc
    assert "a session's agent among them" in desc
    assert "no session" not in desc
    # what did not change is still said
    assert "alive in the last 24 hours" in desc and "one per developer" in desc and "pinned" in desc


def test_explore_runs_no_settled_count_of_its_own():
    # (the proven sort reads the Guild's table for its scores, as it did: only the landing's count is new)
    db = _DB()
    _discover(db, sort="proven")
    assert not [s for s, _p in db.statements if "landing_settled" in s or "settled_30d" in s or "landing_days" in s]
    assert not [p for _s, p in db.statements if "landing_days" in p]
