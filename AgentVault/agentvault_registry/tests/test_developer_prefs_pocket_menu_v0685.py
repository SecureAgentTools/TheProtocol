"""V0685 85-PM: Pocket's tab bar choice follows the account, under its own key in the developer prefs (pocket.menu: which two
places sit between Needs you and Menu, a whole-value replace like every key). A preference, never authority: it decides what a
person sees first, never what anything may do. Red on the base: the key is unknown (404).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import security
from agentvault_registry.database import get_db
from agentvault_registry.routers import developers


class _Result:
    def scalar_one_or_none(self):
        return None


class FakeDB:
    def __init__(self):
        self.executed, self.commits = [], 0

    async def execute(self, stmt, *a, **kw):
        self.executed.append(stmt)
        return _Result()

    async def commit(self):
        self.commits += 1


@pytest.fixture
def rig():
    app = FastAPI()
    app.include_router(developers.router)
    db = FakeDB()

    async def fake_dev():
        return SimpleNamespace(id=4244, email="menu@test.local", is_admin=False)

    async def fake_db():
        yield db
    app.dependency_overrides[security.get_current_developer] = fake_dev
    app.dependency_overrides[get_db] = fake_db
    with TestClient(app) as c:
        yield c, db


def test_the_menu_key_reads_unset_as_null(rig):
    c, _ = rig
    r = c.get("/developers/me/prefs/pocket.menu")
    assert r.status_code == 200, r.text
    assert r.json() == {"key": "pocket.menu", "value": None, "updated_at": None}


def test_the_menu_key_takes_a_whole_value_once(rig):
    c, db = rig
    value = {"v": 1, "places": ["market", "chat"]}
    r = c.put("/developers/me/prefs/pocket.menu", json={"value": value})
    assert r.status_code == 200, r.text
    assert r.json() == {"key": "pocket.menu", "value": value, "saved": True}
    assert len(db.executed) == 1 and db.commits == 1


def test_the_menu_key_still_holds_the_size_cap(rig):
    c, db = rig
    r = c.put("/developers/me/prefs/pocket.menu", json={"value": {"v": 1, "places": ["x" * 20000, None]}})
    assert r.status_code == 413
    assert db.commits == 0


def test_a_neighbouring_unknown_key_is_still_404(rig):
    # control: the allowlist grew by one key, not by a prefix
    c, db = rig
    assert c.get("/developers/me/prefs/pocket.menu_x").status_code == 404
    assert c.put("/developers/me/prefs/pocket.other", json={"value": {}}).status_code == 404
    assert db.commits == 0
