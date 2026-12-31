"""90-SM, the parent's list (DESIGN_90SM, numbers 20 and 21), on a REAL PostgreSQL.

An operator refuses a sibling its network refuses: it asks its parent before money moves, keeps the answer a short while and, when
the parent does not answer, the last one. Nobody but a sibling is asked about, and a network itself asks nobody. Skipped unless
ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no such route, and the sibling is paid.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import federation_sync, teg_partner_keeper as keeper  # noqa: E402
from agentvault_registry.routers import federation_licence as routes  # noqa: E402
from agentvault_registry.services import federation_license_gate as gate, parent_refusals  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
_MIGRATED = False


def _migrate_once():
    global _MIGRATED
    if _MIGRATED:
        return
    wipe = ("import asyncio\nfrom sqlalchemy import text\nfrom sqlalchemy.ext.asyncio import create_async_engine\n"
            "async def w():\n"
            f"    e = create_async_engine({URL!r})\n"
            "    async with e.begin() as c:\n"
            "        await c.execute(text('DROP SCHEMA IF EXISTS public CASCADE'))\n"
            "        await c.execute(text('CREATE SCHEMA public'))\n"
            "    await e.dispose()\n"
            "asyncio.run(w())\n")
    env = {**os.environ, "DATABASE_URL": URL}
    for args in ([sys.executable, "-c", wipe], [sys.executable, "-m", "alembic", "upgrade", "head"]):
        r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0, r.stderr[-3000:]
    _MIGRATED = True


class World:
    def __init__(self, sessions):
        self.sessions, self.answer, self.asked = sessions, (200, {"refused": []}), []

    async def add(self, row):
        async with self.sessions() as s:
            s.add(row)
            await s.commit()
        return row

    async def peer(self, name, *, peer_type="cloud_operator", trust_domain="eu.example", **cols):
        return await self.add(models.PeerRegistry(**{
            "name": name, "base_url": f"https://{name}.example", "status": "ACTIVE", "peer_type": peer_type, "trust_domain": trust_domain,
            "owner_developer_id": self.owner.id, "admin_contact_email": f"ops@{name}.example", "discovery_auth_info": {}, **cols}))

    async def ask(self, registry_id):
        async with self.sessions() as db:
            return await gate.quarantined_registry(db, registry_id)

    async def fetch(self, peer, path):
        self.asked.append((peer.name, path))
        return self.answer


@pytest.fixture
async def w(monkeypatch):
    _migrate_once()
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE peer_registries, federated_registry_compliance, developers CASCADE"))
    world = World(async_sessionmaker(engine, expire_on_commit=False))
    world.owner = await world.add(models.Developer(name="admin", email="admin@example.org", hashed_password="x", is_verified=True,
                                                   is_admin=True))
    monkeypatch.setattr(federation_sync, "peer_fetch_json", world.fetch)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "eu.example")
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.delenv("FEDERATION_LICENCE_MODE", raising=False)
    parent_refusals.forget()
    yield world
    parent_refusals.forget()
    await engine.dispose()


async def _operator(w, monkeypatch):
    await w.peer("eu", peer_type="frame")                               # the parent
    await w.peer("lisbon")                                              # a sibling
    await w.peer("asia", peer_type="frame", trust_domain="asia.example")
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:cloud:amsterdam")


async def test_the_parent_answers_its_own_operators_with_everybody_it_refuses(w):
    good = await w.peer("good")
    held = await w.peer("lisbon")
    gone = await w.peer("black", peer_type="frame", trust_domain="x.example", status="REJECTED")
    await w.peer("unpaid", licence_state="suspended")
    for peer, state in ((held, "quarantined"), (gone, "blacklisted")):
        await w.add(models.FederatedRegistryCompliance(peer_registry_id=peer.id, policy_json={}, policy_hash="1" * 64, policy_version=1,
                                                       federation_status=state))
    async with w.sessions() as db:
        got = await routes.operator_asks_what_is_refused(spiffe_id="spiffe://eu.example/operator/amsterdam", db=db)
    assert sorted((r["name"], r["state"]) for r in got["refused"]) == [("black", "blacklisted"), ("lisbon", "quarantined"),
                                                                       ("unpaid", "suspended")]
    assert good.name not in {r["name"] for r in got["refused"]}
    for caller in ("spiffe://eu.example/registry", "spiffe://asia.example/operator/amsterdam"):
        async with w.sessions() as db:
            with pytest.raises(HTTPException) as no:
                await routes.operator_asks_what_is_refused(spiffe_id=caller, db=db)
        assert no.value.status_code == 403
    assert w.asked == [], "a network asks nobody"
    assert await w.ask("registry-lisbon") == ("lisbon", "quarantined")
    assert await w.ask("good") is None and w.asked == []


async def test_an_operator_refuses_the_sibling_its_parent_refuses(w, monkeypatch):
    await _operator(w, monkeypatch)
    w.answer = (200, {"refused": [{"name": "Registry-Lisbon", "base_url": "", "state": "suspended"}]})
    assert await w.ask("registry-lisbon") == ("lisbon", "parent:suspended")
    assert w.asked == [("eu", parent_refusals.PATH)]
    assert await w.ask("lisbon") is not None and len(w.asked) == 1, "an answer stands for a short while"
    assert await w.ask("registry-eu") is None and await w.ask("registry-asia") is None, "only a sibling is asked about"
    async with w.sessions() as db:
        with pytest.raises(HTTPException) as no:
            await gate.assert_registry_not_quarantined(db, "registry-lisbon", context="a test")
    assert no.value.status_code == 403 and "refused by this registry's network" in no.value.detail
    async with w.sessions() as db:
        lisbon = (await db.execute(text("SELECT id FROM peer_registries WHERE name = 'lisbon'"))).scalar()
        assert not await keeper.may_be_told(db, await db.get(models.PeerRegistry, lisbon)), "nor put back on the ledger's list"


async def test_the_address_names_the_sibling_too(w, monkeypatch):
    await _operator(w, monkeypatch)
    w.answer = (200, {"refused": [{"name": "another-name", "base_url": "https://lisbon.example/", "state": "quarantined"}]})
    assert await w.ask("lisbon") == ("lisbon", "parent:quarantined")


async def test_a_parent_that_does_not_answer_its_last_answer_and_with_none_nothing_changes(w, monkeypatch):
    await _operator(w, monkeypatch)
    w.answer = (0, {"error": "no answer"})
    assert await w.ask("lisbon") is None and len(w.asked) == 1
    assert await w.ask("lisbon") is None and len(w.asked) == 1, "not asked again at once"
    parent_refusals.forget()
    w.answer = (200, {"refused": [{"name": "lisbon", "state": "suspended"}]})
    assert await w.ask("lisbon") is not None
    w.answer = (404, {"detail": "Not Found"})                                        # an older parent, or a parent that is down
    parent_refusals._kept["tried"] -= parent_refusals.STANDS_S + 1
    assert await w.ask("lisbon") == ("lisbon", "parent:suspended") and len(w.asked) == 3
    w.answer = (200, {"refused": []})
    parent_refusals._kept["tried"] -= parent_refusals.STANDS_S + 1
    assert await w.ask("lisbon") is None, "taken back by the parent: paid again"
