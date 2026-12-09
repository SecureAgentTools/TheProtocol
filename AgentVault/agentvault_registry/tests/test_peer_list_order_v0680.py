"""V0680 80-PL (from 79-TH2's hand-in): every peer list that pages is a partition.

The admin peer list (GET /api/v1/admin/federation/peers/all) and its siblings paged peer_registries with OFFSET and LIMIT and no ORDER BY, so
the database was free to return the rows in any order on each page: past one page a row could appear twice or never (CLAUDE.md, PART 1: a
paginated feed needs a unique tiebreak). Each now orders by the primary key.

Held by compiling the statement each one sends, for Postgres, never by paging a small fixture: three rows come back in insertion order with or
without the ORDER BY, so a fixture test passes on the defect.
"""
from __future__ import annotations

import pytest
from sqlalchemy.dialects import postgresql

from agentvault_registry.crud import crud_peer_registry as crud
from agentvault_registry.routers import admin_federation


class _Result:
    def scalars(self):
        return self

    def all(self):
        return []

    def scalar(self):
        return 0


class _Db:
    """Records every statement sent; answers nothing."""

    def __init__(self):
        self.sent = []

    async def execute(self, stmt, params=None):
        self.sent.append(stmt)
        return _Result()


def _sql(stmt) -> str:
    return " ".join(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).split())


def _paged(db: _Db) -> str:
    """The one statement that pages (the routes also send a count, which does not)."""
    paged = [s for s in map(_sql, db.sent) if " LIMIT " in s]
    assert len(paged) == 1, paged
    return paged[0]


CASES = [
    ("crud.get_peer_registries_by_status (the pending list)", lambda db: crud.get_peer_registries_by_status(db, "PENDING_APPROVAL", skip=20, limit=10)),
    ("crud.list_active_peer_registries_all (the registry-card sync)", lambda db: crud.list_active_peer_registries_all(db, skip=20, limit=10)),
    ("crud.list_active_peer_registries (the public list)", lambda db: crud.list_active_peer_registries(db, skip=20, limit=10)),
    ("crud.get_peer_registries_by_owner (my registrations)", lambda db: crud.get_peer_registries_by_owner(db, 7, skip=20, limit=10)),
    ("GET /admin/federation/peers/all", lambda db: admin_federation.list_all_peer_registries(status=None, skip=20, limit=10, db=db, current_admin=None)),
    ("GET /admin/federation/peers/all?status=", lambda db: admin_federation.list_all_peer_registries(status="REJECTED", skip=20, limit=10, db=db,
                                                                                                    current_admin=None)),
]


@pytest.mark.parametrize("name,call", CASES, ids=[c[0] for c in CASES])
async def test_each_peer_list_orders_by_its_key_before_it_pages(name, call):
    db = _Db()
    await call(db)
    sql = _paged(db)
    assert "ORDER BY peer_registries.id" in sql, f"{name} pages with no unique order: {sql}"
    assert sql.index("ORDER BY peer_registries.id") < sql.index(" LIMIT "), sql
    assert "LIMIT 10 OFFSET 20" in sql, sql


def test_the_check_reads_an_order_it_is_shown_and_refuses_one_that_is_not():
    """The instrument, on two statements built here: one that orders by the key passes, one that does not is refused."""
    from sqlalchemy import select
    from agentvault_registry import models
    ordered = select(models.PeerRegistry).order_by(models.PeerRegistry.id).offset(20).limit(10)
    unordered = select(models.PeerRegistry).offset(20).limit(10)
    assert "ORDER BY peer_registries.id" in _sql(ordered)
    assert "ORDER BY" not in _sql(unordered)
