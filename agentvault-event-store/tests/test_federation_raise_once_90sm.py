"""V0691 90-SM: a proposal a registry raises to the federation twice is one row, and the second raise is answered with it.

The two functions run from the service's own source (the module imports the database; no DB, no network, like
test_federation_veto_served.py), over a stand-in session that keeps the rows and records the order of what was asked.

Run: python -m pytest tests/test_federation_raise_once_90sm.py -q   (needs pytest only)
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

ROOT = pathlib.Path(__file__).resolve().parents[1]
if not (ROOT / "src").is_dir():
    ROOT = pathlib.Path("/app")
SERVICE = ROOT / "src" / "services" / "federation_governance.py"


class _Column:
    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return (self.name, other)

    __hash__ = object.__hash__


class _Proposal:
    id, created_at = _Column("id"), _Column("created_at")
    origin_registry_id, origin_proposal_id = _Column("origin_registry_id"), _Column("origin_proposal_id")

    def __init__(self, **fields):
        self.__dict__.update(fields)


class _Query:
    def __init__(self):
        self.wanted = []

    def where(self, *conditions):
        self.wanted += conditions
        return self

    def order_by(self, *columns):
        return self

    def limit(self, n):
        return self


class _Session:
    def __init__(self):
        self.rows, self.asked = [], []

    async def execute(self, statement, params=None):
        if isinstance(statement, str):
            self.asked.append(params["k"])
            return None
        self.asked.append("read")
        found = [r for r in self.rows if all(getattr(r, name) == value for name, value in statement.wanted)]
        return SimpleNamespace(scalar_one_or_none=lambda: found[0] if found else None)

    def add(self, row):
        self.rows.append(row)

    async def commit(self):
        self.asked.append("commit")

    async def refresh(self, row):
        pass


def _create():
    tree = ast.parse(SERVICE.read_text(encoding="utf-8"))
    wanted = ("_raised_before", "create_federation_proposal")
    found = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name in wanted]
    ns = {"Optional": Optional, "AsyncSession": object, "FederationProposal": _Proposal, "FederationOperator": None,
          "select": lambda model: _Query(), "text": lambda words: words, "uuid": uuid, "datetime": datetime,
          "timedelta": timedelta, "timezone": timezone, "logger": SimpleNamespace(info=lambda *a, **k: None)}
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[future, *found], type_ignores=[])), str(SERVICE), "exec"), ns)
    return ns["create_federation_proposal"]


def _raise(create, db, registry="spiffe://eu.example/service/registry", number=7, title="Raise the minimum bond"):
    return asyncio.run(create(db=db, title=title, description="d", policy_diff=None, origin_registry_id=registry,
                              origin_proposal_id=number, origin_tally={"status": "PASSED", "quorum_met": True},
                              proposer_operator_name="origin"))


def test_the_second_raise_is_answered_with_the_first_row():
    create, db = _create(), _Session()
    first = _raise(create, db)
    again = _raise(create, db, title="Raise the minimum bond, again")
    assert again is first and len(db.rows) == 1 and first.title == "Raise the minimum bond"
    lock = "federation-proposal:spiffe://eu.example/service/registry:7"
    assert db.asked == [lock, "read", "commit", lock, "read"]          # the lock is taken before the look


def test_another_registry_or_another_number_has_its_own_row():
    create, db = _create(), _Session()
    rows = [_raise(create, db), _raise(create, db, registry="spiffe://asia.example/service/registry"),
            _raise(create, db, number=8)]
    assert len({id(r) for r in rows}) == 3 and len(db.rows) == 3


def test_a_proposal_without_a_number_is_always_new():
    create, db = _create(), _Session()
    assert _raise(create, db, number=None) is not _raise(create, db, number=None)
    assert len(db.rows) == 2 and db.asked == ["commit", "commit"]
