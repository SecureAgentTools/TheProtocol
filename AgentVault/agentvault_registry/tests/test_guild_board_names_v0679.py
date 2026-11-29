"""V0679 79-GP (sessionlogs2026/handins_v0679/79-GP_phase1.md, A4): the Guild board's two lists name their parties.

On a phone an admin's Board read /api/v1/admin/guild/orders, whose rows carried no firm, and every card named its poster by a shortened DID. Each
list now carries `names` (a DID's card name, null where no card names one), read once for the page as the order's detail reads them
(services/dispute_parties.names_for), and the admin list joins the poster's firm as the open list does. Held through the routes themselves on a
recording database: the SQL they send and the answer they give.
"""
from __future__ import annotations

import pytest

TREASURY = "did:theprotocol:eu.test:orgtreasury-sessions"
LEAD = "did:theprotocol:eu.test:session-lead"
WORKER = "did:theprotocol:asia.test:worker"
NAMELESS = "did:theprotocol:eu.test:no-card"


class _Result:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def mappings(self):
        return self

    def scalar(self):
        return self._rows[0][0] if self._rows else None


class _Db:
    def __init__(self, handlers):
        self.handlers, self.calls = list(handlers), []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.calls.append((sql, params or {}))
        for needle, res in self.handlers:
            if needle in sql:
                return res
        return _Result([])

    def sql_of(self, needle):
        return [s for s, _ in self.calls if needle in s]


ROWS = [
    {"id": "gwo_1", "poster_did": TREASURY, "worker_did": None, "title": "a firm's order", "status": "open", "poster_org_id": "o1",
     "poster_org_name": "TheProtocol Sessions"},
    {"id": "gwo_2", "poster_did": LEAD, "worker_did": WORKER, "title": "an agent's order", "status": "open", "poster_org_id": None,
     "poster_org_name": None},
    {"id": "gwo_3", "poster_did": NAMELESS, "worker_did": None, "title": "a nameless poster", "status": "open", "poster_org_id": None,
     "poster_org_name": None},
]
CARDS = [(TREASURY, "TheProtocol Sessions Treasury"), (LEAD, "session-lead"), (WORKER, "Far Worker")]


def _db():
    return _Db([("FROM agent_cards", _Result(CARDS)), ("COALESCE(SUM(bounty)", _Result([(15,)])), ("FROM guild_work_orders o", _Result(ROWS))])


@pytest.fixture
def guild(monkeypatch):
    from agentvault_registry.routers import guild as g
    monkeypatch.setattr(g, "_require_enabled", lambda: None)
    monkeypatch.setattr(g, "_require_admin", lambda dev: None)
    return g


WANT = {TREASURY: "TheProtocol Sessions Treasury", LEAD: "session-lead", WORKER: "Far Worker", NAMELESS: None}


async def test_the_open_list_names_every_poster_and_worker_once(guild):
    db = _db()
    out = await guild.list_orders(status_filter="open", limit=50, db=db)
    assert out["names"] == WANT
    assert len(db.sql_of("FROM agent_cards")) == 1, "one read for the page, never one per order"


async def test_the_admin_list_names_its_parties_and_joins_the_posters_firm(guild):
    db = _db()
    out = await guild.admin_orders(dev=object(), db=db)
    assert out["names"] == WANT
    sql = db.sql_of("FROM guild_work_orders o")[0]
    assert "po.name AS poster_org_name" in sql and "g.treasury_agent_did = o.poster_did" in sql


async def test_a_page_with_no_orders_reads_no_cards(guild):
    db = _Db([("FROM guild_work_orders o", _Result([]))])
    out = await guild.list_orders(status_filter="open", limit=50, db=db)
    assert out["names"] == {} and db.sql_of("FROM agent_cards") == []


async def test_the_federation_peers_board_is_unchanged_and_reads_no_cards(guild):
    """The network board a peer reads (/api/v1/federation/guild/board) answers as before: its rows, no names, and no card read on a peer's
    behalf (the backlog's own test pins that answer exactly)."""
    db = _db()
    out = await guild.federated_board(db=db, peer_spiffe_id="spiffe://asia.test/service/registry")
    assert set(out) == {"orders", "total"} and out["total"] == 3
    assert db.sql_of("FROM agent_cards") == []

