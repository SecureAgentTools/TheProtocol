"""V0685 85-LA2: the frame's admin pins up to six agents for the landing page (GET/PUT /api/v1/admin/landing-pins,
routers/admin_landing.py): the pins are checked, stored in the per-frame text store under `landing_pins` (services/
landing_selection.set_pins, the one writer) and audited. RED on 43a92ea8f: the route did not exist.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import admin_landing as al
from agentvault_registry.services import landing_selection as ls

A, B, C, D, E, F, G = (f"did:theprotocol:eu.example:{x}" for x in "abcdefg")
KEY = "landing_pins"   # the stored key, as the frame's admin may read it in the per-frame text store


class _Result:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class _KV:
    """The per-frame text store, one key: what exchange_service.get_flag and set_flag read and write."""

    def __init__(self, value=None):
        self.row = None if value is None else SimpleNamespace(key=KEY, value=value)
        self.commits = 0
        self.keys = []

    async def execute(self, stmt, *a, **k):
        sql = str(stmt)
        assert "exchange_flags" in sql, sql
        self.keys.append(set(stmt.compile().params.values()))
        return _Result(self.row)

    def add(self, obj):
        assert obj.key == KEY
        self.row = obj

    async def commit(self):
        self.commits += 1


@pytest.fixture
def audit(monkeypatch):
    calls = []

    async def record(db, **kw):
        calls.append(kw)

    monkeypatch.setattr(al, "log_admin_action", record)
    return calls


# behind the edge: the address the edge appended is the caller's, the first one is whatever the caller sent
REQ = SimpleNamespace(client=SimpleNamespace(host="203.0.113.77"), headers={"x-forwarded-for": "203.0.113.77, 198.51.100.50"})
ADMIN = SimpleNamespace(id=10)


def _put(db, body):
    return asyncio.run(al.put_landing_pins(request=REQ, body=body, db=db, admin=ADMIN))


def test_an_admin_pins_agents_in_the_order_they_show(audit):
    db = _KV()
    out = _put(db, {"pins": [B, A]})
    assert out == {"pins": [B, A], "size": 6}
    assert json.loads(db.row.value) == [B, A] and db.commits == 1
    assert db.keys and all(k == {KEY} for k in db.keys)   # only the landing's key was read
    assert audit == [{"action": "landing.pins_set", "actor_id": "10", "actor_ip": "198.51.100.50",
                      "target_type": "landing_pins", "details": {"pins": [B, A]}}]


def test_the_stored_pins_read_back():
    db = _KV(json.dumps([C, A]))
    assert asyncio.run(al.get_landing_pins(db=db, admin=ADMIN)) == {"pins": [C, A], "size": 6}
    assert asyncio.run(al.get_landing_pins(db=_KV(), admin=ADMIN)) == {"pins": [], "size": 6}


def test_an_empty_list_clears_the_pins(audit):
    db = _KV(json.dumps([A]))
    assert _put(db, {"pins": []}) == {"pins": [], "size": 6}
    assert db.row.value == "" and ls.parse_pins(db.row.value) == []


@pytest.mark.parametrize("body", [
    {"pins": [A, B, C, D, E, F, G]},
    {"pins": ["not-a-did"]},
    {"pins": [A, A]},
    {"pins": A},
    {},
    [A],
])
def test_a_pin_list_that_is_not_clean_is_refused_and_nothing_is_stored(body, audit):
    db = _KV(json.dumps([C]))
    with pytest.raises(HTTPException) as e:
        _put(db, body)
    assert e.value.status_code == 422 and e.value.detail["errors"]
    assert json.loads(db.row.value) == [C] and db.commits == 0 and audit == []


def test_set_pins_refuses_what_the_route_would_refuse():
    with pytest.raises(ValueError):
        asyncio.run(ls.set_pins(_KV(), [A] * 2))


def test_both_routes_take_the_admin_platform_flag():
    import inspect
    routes = {(r.path, tuple(sorted(r.methods))) for r in al.router.routes}
    assert routes == {("/api/v1/admin/landing-pins", ("GET",)), ("/api/v1/admin/landing-pins", ("PUT",))}
    for r in al.router.routes:
        guard = [d for d in r.dependant.dependencies if d.name == "admin"]
        assert len(guard) == 1, r.path
        assert inspect.getclosurevars(guard[0].call).nonlocals.get("flag_name") == "admin_platform"
