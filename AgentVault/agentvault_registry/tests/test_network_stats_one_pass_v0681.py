"""V0681 80-F2 (order gwo_04aab06be9d3a1446055510f), discovery 3: Discovery's four figures read "-" on Sandbox Gallery while the page said
Refreshing, at the tour's steps 3 and 4. Measured on Gallery (2026-11-30, as a guest, three rounds): GET /federation/network-stats answered 200 in
2.07 to 2.39 s; on its database (30,560 cards, 111 MB) the three agent_cards scans behind it took 553, 1,336 and 253 ms, each reading every card's
JSON again. One pass, with each card's source read once (OFFSET 0 keeps the planner from copying the read into every FILTER), took 750 to 765 ms
over the same rows and returns the same figures.

The handler is called with a recording session: the cards are read in ONE statement, the source is read once per card, and every figure keeps its
meaning (a mirror is a card whose card_data names a federation source; local, active and paid as before). RED before: three statements read
agent_cards.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agentvault_registry.routers.federation_public import get_federation_network_stats


class _Result:
    def __init__(self, row=None, scalar=None, rows=None):
        self._row, self._scalar, self._rows = row, scalar, rows or []

    def one(self):
        return self._row

    def scalar(self):
        return self._scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self._rows)


class _Recording:
    """Answers the handler's reads by the table each statement reads; keeps every statement's SQL."""

    def __init__(self):
        self.sql: list[str] = []

    async def execute(self, stmt, params=None):
        q = " ".join(str(stmt).split())
        self.sql.append(q)
        low = q.lower()
        if "peer_registries" in low:
            return _Result(rows=[])
        if "from agent_cards" in low:
            # the one pass: mirrors, local active cards, local paid cards, distinct active agents
            return _Result(row=(30549, 11, 2, 9778))
        if "from agents" in low and "last_active_at" in low:
            return _Result(row=(5, 3))
        if "from agents" in low:
            return _Result(scalar=11)
        return _Result(row=(0, 0), scalar=0)


def _cards_statements(db: _Recording) -> list[str]:
    return [q for q in db.sql if "agent_cards" in q.lower()]


def test_the_cards_are_read_in_one_statement():
    db = _Recording()
    asyncio.run(get_federation_network_stats(db=db))
    assert len(_cards_statements(db)) == 1, _cards_statements(db)


def test_each_cards_source_is_read_once_behind_a_fence():
    db = _Recording()
    asyncio.run(get_federation_network_stats(db=db))
    (q,) = _cards_statements(db)
    assert q.count("federation_metadata,source_registry") == 1, q
    assert "OFFSET 0" in q.upper(), q


def test_every_figure_keeps_its_meaning():
    db = _Recording()
    out = asyncio.run(get_federation_network_stats(db=db))
    assert out["crossRegistryAgents"] == 30549
    assert out["localAgents"] == 11 and out["activeAgents"] == 11
    assert out["paidServices"] == 2
    assert out["networkAgents"] == 9778
    assert out["totalAgents"] == 11
    assert (out["activeAgents24h"], out["activeAgents15m"]) == (5, 3)
