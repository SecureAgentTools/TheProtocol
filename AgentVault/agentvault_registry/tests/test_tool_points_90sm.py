"""V0691 90-SM C4: three of the tool points. A bundle is named by either id its create answers; the invite code list's one
page is not called a total; the simulation's map shows the registries this one trusts and nobody else's."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.mcp import tools_admin
from agentvault_registry.routers import admin_simulation, agent_locations, bundles, bundles_admin
from agentvault_registry.services.bundles import service

ROW = "0b7e7c1e-1111-4222-8333-944444444444"
NAME = "bdl_0123456789abcdef0123456789abcdef"


class _Db:
    """One bundle whose manifest says NAME and whose row is ROW. `asked` keeps the statements."""

    def __init__(self, known=True):
        self.known, self.asked = known, []

    async def execute(self, statement, params=None):
        self.asked.append((str(statement), params))
        found = (ROW,) if self.known and (params or {}).get("b") == NAME else None
        return SimpleNamespace(first=lambda: found)


async def test_either_id_names_the_row_and_nothing_else_does():
    db = _Db()
    assert await service.row_id_of(db, ROW) == ROW and db.asked == []
    assert await service.row_id_of(db, NAME) == ROW and "manifest_json->>'bundle_id'" in db.asked[0][0]
    assert await service.row_id_of(_Db(known=False), NAME) is None
    assert await service.row_id_of(db, "latest") is None
    with pytest.raises(HTTPException) as e:
        await bundles.row_of(db, "latest")
    assert e.value.status_code == 404


async def test_restore_and_delete_take_the_bundle_id_and_act_on_the_row(monkeypatch):
    seen = {}

    async def restore(**kw):
        seen["restore"] = kw["bundle_row_id"]
        return {"restored": True}

    async def delete(db, row_id, developer_id, is_admin=False):
        seen["delete"] = row_id
        return True

    async def nothing(*a, **kw):
        return None, None

    monkeypatch.setattr(service, "restore_bundle", restore)
    monkeypatch.setattr(service, "delete_bundle", delete)
    monkeypatch.setattr(service, "idempotency_lookup", nothing)
    monkeypatch.setattr(service, "idempotency_store", nothing)
    monkeypatch.setattr(bundles, "_emit_bundle", lambda *a, **kw: None)
    developer = SimpleNamespace(id=7, is_admin=False)
    body = bundles.RestoreRequest()
    await bundles.restore_bundle(bundle_id=NAME, body=body, idempotency_key=None, current_developer=developer, db=_Db())
    await bundles.delete_bundle(bundle_id=NAME, current_developer=developer, db=_Db())
    assert seen == {"restore": ROW, "delete": ROW}


@pytest.mark.parametrize("door", [bundles.get_manifest, bundles.download_bundle, bundles.delete_bundle,
                                  bundles_admin.hide_bundle, bundles_admin.unhide_bundle])
async def test_a_name_nothing_carries_is_404_at_the_door(door):
    kwargs = {"bundle_id": NAME, "db": _Db(known=False)}
    kwargs["current_admin" if door.__module__.endswith("admin") else "current_developer"] = SimpleNamespace(id=7)
    if door is bundles_admin.hide_bundle:
        kwargs["body"] = SimpleNamespace(reason="x")
    with pytest.raises(HTTPException) as e:
        await door(**kwargs)
    assert e.value.status_code == 404 and e.value.detail == "Bundle not found"


@pytest.mark.parametrize("rows, limit, more", [(2, 2, True), (1, 2, False), (0, 100, False)])
async def test_one_page_of_invite_codes_is_not_called_a_total(monkeypatch, rows, limit, more):
    async def get(auth, path, params=None):
        return [{"code": str(i)} for i in range(rows)]

    monkeypatch.setattr(tools_admin, "_admin_get", get)
    out = await tools_admin.get_invite_codes(object(), limit=limit, offset=4)
    assert "total" not in out and (out["count"], out["offset"], out["more"]) == (rows, 4, more)


async def test_the_simulation_map_is_this_registrys_trusted_list(monkeypatch):
    async def trusted(db):
        return [{"name": "Beta", "url": "http://beta:8000", "public_url": "https://beta.example.org", "hop": 1,
                 "trust_domain": "beta.example.org"},
                {"name": "Gamma", "url": "https://gamma.example.org", "hop": 2}]

    class _NoCalls:
        def __init__(self, *a, **kw):
            raise AssertionError("the map is built from the trusted list, with no call of its own")

    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", trusted)
    monkeypatch.setattr(admin_simulation.httpx, "AsyncClient", _NoCalls)
    monkeypatch.setattr(admin_simulation, "local_trust_domain", lambda: "alpha.example.org")
    out = await admin_simulation.get_federation_topology(db=object())
    assert [(r["id"], r["name"], r["url"], r["hop_depth"]) for r in out["registries"]] == [
        ("alpha.example.org", "alpha.example.org", "", 0),
        ("beta.example.org", "Beta", "https://beta.example.org", 1),
        ("Gamma", "Gamma", "https://gamma.example.org", 2)]
    assert out["edges"] == [{"source": "alpha.example.org", "target": "beta.example.org"}]
