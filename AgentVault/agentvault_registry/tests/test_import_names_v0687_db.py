"""V0687 87-IM and V0688 87-KS: which DID an imported agent has, what an import replaces of an agent, and which rows of `agents` sign in, on a
REAL Postgres and through the routes.

- an agent that comes in from a file is new here and gets a DID of this registry, whatever DID the file carries: the agent import, the
  restore of a bundle (an upload, a .json export, a stored bundle), the two forks, a clone. The answer names the old and the new one;
- it keeps its DID in one case: it stands here, it is the caller's own and it is to be replaced ("overwrite"). Then its row stays as it is,
  with its credentials and all the registry keeps about it, and so do the rows of every table that hangs on it: what the file carries of the
  owner's parts takes their place, but for what the registry wrote on the card and the versions and pipelines in use. The answer says where
  a new client secret comes from. An agent that is not active is not replaced;
- "skip" makes nothing for a DID that stands here, as an agent or as the mirror of one; the mode "mirror" is refused;
- an account the registry keeps itself (an organization's or a listing's treasury, the exchange's gateway), an account of the ledger and
  an agent whose home is another registry have no sign-in (identifiers.no_sign_in): no token for their credentials or from their owner's
  session, no new credentials, no import over them, and a token that runs is refused. The registry's own acts go on;
- such an account pays for no call of a person that names it as the payer, whoever made it and whoever asks, and for no agent that was
  spawned in its name. A pipeline template is bought with an agent of one's own, within what the agent may spend;
- the registry asks the ledger for a token in the name of an agent, an organization's treasury or the gateway, and in no other;
- an organization's treasury and the gateway are set up over no row the registry did not write itself;
- a token exchange is for an agent's name (the ANP registration of a did:wba name is test_anp_register_v0688_db).

The schema is the one the migrations build (`alembic upgrade head`): a bundle's tables and the index that links a card to its agent are
declared by no model.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import json
import os
import pathlib
import re
import subprocess
import sys
import textwrap
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import Depends, FastAPI, HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import identifiers, models, security  # noqa: E402
from agentvault_registry.services import agent_replacement, spawn_anchor  # noqa: E402
from agentvault_registry.services.bundles import format as bundle_format  # noqa: E402
from agentvault_registry.services.bundles import service as bundles  # noqa: E402
from tests._agent_names import HERE, KEPT_HERE, LEDGERS, NAMES, some  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
FRESH = re.compile(r"did:theprotocol:here\.example:[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
PASSWORD, SECRET = "the owner's password", "the agent's secret"
EXPORT_VERSION = "1.0.0"


_MIGRATED = False


def _migrate_once():
    """One schema for this file, as the migrations build it; every test then begins with empty tables."""
    global _MIGRATED
    if _MIGRATED:
        return
    code = textwrap.dedent(f"""
        import asyncio
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        async def wipe():
            e = create_async_engine({DB!r})
            async with e.begin() as c:
                await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await c.execute(text("CREATE SCHEMA public"))
            await e.dispose()
        asyncio.run(wipe())
        from alembic.config import Config
        from alembic import command
        c = Config()
        c.set_main_option("script_location", {str(ALEMBIC)!r})
        command.upgrade(c, "head")
        # V0688 88-LN: the migrations now put the rule on the names of agents into the schema (0328_agent_names_rule). This file tests what the
        # code refuses by itself, with rows the rule would keep out, and tests the rule where it says so (test_every_way_in_keeps_a_rule_on_the_names
        # adds it by hand): the schema's own is taken out here. tests/test_agent_names_rule_v0688_db.py tests the migration.
        async def lift():
            e = create_async_engine({DB!r})
            async with e.begin() as conn:
                await conn.execute(text("ALTER TABLE agents DROP CONSTRAINT IF EXISTS agents_did_form"))
            await e.dispose()
        asyncio.run(lift())
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=DB), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    _MIGRATED = True


class Files:
    """The bundles' storage, in memory."""

    def __init__(self):
        self.kept = {}

    async def write(self, bundle_id, kind, data):
        self.kept[bundle_id] = data
        return bundle_id

    async def read(self, key):
        return self.kept[key]


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry import database
    from agentvault_registry.core import secret_hash
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import (admin_agents, agents_export_import, anp_discovery, auth_secure, developers, onboarding,
                                             organizations)
    from agentvault_registry.routers import bundles as bundle_routes
    from agentvault_registry.services import anp_enrollment
    from agentvault_registry.services.export_import_service import export_import_service
    from tests._doubles import StrictEmitter
    _migrate_once()
    salt = secret_hash.bcrypt.gensalt
    monkeypatch.setattr(secret_hash.bcrypt, "gensalt", lambda: salt(4))          # slow on purpose, and every import makes a secret
    for name in ("AGENT_RBAC_MODE", "OPA_ENABLED", "API_TEST_EXECUTION_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(identifiers.DID_ISSUER_ENV, HERE)
    emitter, files = StrictEmitter(), Files()

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(shared_limiter, "enabled", False)
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)
    for module in ("event_emitter", "routers.admin_agents", "routers.onboarding"):
        monkeypatch.setattr(f"agentvault_registry.{module}.get_event_emitter", lambda: emitter)
    monkeypatch.setattr(export_import_service, "event_emitter", emitter)
    monkeypatch.setattr(agents_export_import, "_agent_created_notice", lambda *a, **k: None)
    monkeypatch.setattr(bundle_routes, "_emit_bundle", lambda *a, **k: None)
    monkeypatch.setattr(bundles, "get_bundle_storage", lambda: files)
    for name in ("_provision_teg_profile", "_emit_enrollment_event", "_emit_agent_created"):
        if hasattr(anp_enrollment, name):
            monkeypatch.setattr(anp_enrollment, name, quiet)
    engine = create_async_engine(DB, pool_size=8)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    app = FastAPI()
    register_error_handlers(app)
    app.state.limiter = shared_limiter
    for router in (admin_agents.router,):
        app.include_router(router)
    for router in (agents_export_import.router, bundle_routes.router, auth_secure.router, onboarding.router, developers.router,
                   anp_discovery.router):
        app.include_router(router, prefix="/api/v1")
    app.include_router(organizations.router)

    @app.get("/who")
    async def who(agent=Depends(security.get_current_agent)):
        return {"did": agent.did}

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    w = SimpleNamespace(mk=mk, app=app, emitter=emitter, files=files, secret=security.hash_password(SECRET), ids={}, person={},
                        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("100.64.0.9", 1)), base_url="http://registry.test"))
    async with mk() as s:
        await s.execute(text("TRUNCATE developers, agent_cards, organizations, oauth_token_exchanges RESTART IDENTITY CASCADE"))
        for name in ("owner", "stranger", "admin"):
            dev = models.Developer(name=name, email=f"{name}@test.local", hashed_password=security.hash_password(PASSWORD), is_verified=True,
                                   is_admin=name == "admin")
            s.add(dev)
            await s.flush()
            w.ids[name] = dev.id
            w.person[name] = {"Authorization": f"Bearer {security.create_access_token(data={'sub': str(dev.id)})}"}
        await s.commit()
    w.mine, w.theirs = await stands(w, some()), await stands(w, some(), by="stranger")
    yield w
    await w.client.aclose()
    await asyncio.sleep(0)
    await engine.dispose()


# ── rows, and what is asked of them ──────────────────────────────────────────────────────────────────────────────

async def stands(w, did, by="owner", client_id=None, status="active", **more):
    """A row of `agents` with a secret we know, and its card."""
    async with w.mk() as s:
        s.add(models.Agent(did=did, client_id=client_id or f"c-{uuid.uuid4().hex}", hashed_client_secret=w.secret, status=status,
                           creator_developer_id=w.ids[by], **more))
        await s.flush()
        s.add(card(did, w.ids[by]))
        await s.commit()
    return did


def card(did, developer):
    return models.AgentCard(id=uuid.uuid4(), developer_id=developer, agent_did=did, name="it", description="", is_active=True,
                            card_data={"did": did, "name": "it"})


async def mirrored(w):
    """Another registry's agent as this one knows it: a card, and no row of `agents`."""
    did = some("did:theprotocol:peer.example:{}")
    async with w.mk() as s:
        s.add(card(did, w.ids["stranger"]))
        await s.commit()
    return did


async def rows(w, sql, **p):
    async with w.mk() as s:
        return [dict(r) for r in (await s.execute(text(sql), p)).mappings().all()]


async def everything(w):
    """Every row of `agents` (but for when the agent was last seen) and of `agent_cards`: equal before and after means that nothing
    was written."""
    agents = await rows(w, "SELECT * FROM agents ORDER BY id")
    return [{k: v for k, v in r.items() if k != "last_active_at"} for r in agents], await rows(w, "SELECT * FROM agent_cards ORDER BY id")


async def agent(w, did):
    found = await rows(w, "SELECT * FROM agents WHERE did = :d", d=did)
    return found[0] if found else None


async def token(w, did):
    """A token as the sign-in makes it, from the row as it stands."""
    async with w.mk() as s:
        row = (await s.execute(text("SELECT id, did, hashed_client_secret FROM agents WHERE did = :d"), {"d": did})).first()
    return security.create_access_token(data=security.agent_token_claims(row))


def sign_in(w, client_id, secret):
    return w.client.post("/api/v1/auth/agent/token", data={"username": client_id, "password": secret})


def who(w, bearer):
    return w.client.get("/who", headers={"Authorization": f"Bearer {bearer}"})


# ── the ways in ──────────────────────────────────────────────────────────────────────────────────────────────────

def export(did):
    return {"export_version": EXPORT_VERSION, "export_id": "e", "agent": {"did": did, "name": "x"}, "metadata": {"original_did": did}}


def tpb(*dids, **carries):
    manifest = bundle_format.build_manifest(bundle_id="b", bundle_kind="snapshot", name="n", description="d", purpose_hint="backup",
                                            exporter={}, contents_summary={}, restore_compatible=["theprotocol"])
    return bundle_format.pack_bundle(manifest=manifest, agent_payloads=[{"did": d, "name": "x", **carries} for d in dids])


async def stored(w, *dids, **carries):
    """A bundle of the owner's, stored on this registry."""
    key = uuid.uuid4().hex
    w.files.kept[key] = tpb(*dids, **carries)
    async with w.mk() as s:
        bundle = (await s.execute(text(
            "INSERT INTO agent_bundles (bundle_kind, name, manifest_json, bundle_sha256, bundle_size_bytes, storage_key, source_dev_id) "
            "VALUES ('snapshot', 'n', '{}', 'x', 1, :k, :o) RETURNING id"), {"k": key, "o": w.ids["owner"]})).scalar_one()
        await s.commit()
    return str(bundle)


def came(r):
    """What an import answered: the agent it made, if it made one, and all it said."""
    assert r.status_code == 200, r.text
    d = r.json()
    if "produced_agents" in d:
        made, = d["produced_agents"] or [{}]
        return SimpleNamespace(ok=d["success"], did=made.get("did"), client_id=made.get("client_id"), secret=made.get("client_secret"),
                               said=" ".join(d["warnings"] + d["errors"]))
    new = d["new_credentials"] or {}
    return SimpleNamespace(ok=d["success"], did=d["agent_did"], client_id=new.get("client_id"), secret=new.get("client_secret"),
                           said=" ".join(d["warnings"] + d["errors"]), counts=d["statistics"])


async def by_agent_import(w, did, conflict, carries={}, **more):
    return came(await w.client.post("/api/v1/agents/import", headers=w.person["owner"], json={
        "export_data": {**export(did), **carries}, "options": {"conflict_resolution": conflict, **more}}))


async def by_upload(w, did, conflict, carries={}, **more):
    return came(await w.client.post("/api/v1/bundles/restore-from-upload", headers=w.person["owner"],
                                    files={"file": ("a.tpb", tpb(did, **carries))}, data={"conflict_resolution": conflict, **more}))


async def by_export_file(w, did, conflict, carries={}, **more):
    return came(await w.client.post("/api/v1/bundles/restore-from-upload", headers=w.person["owner"], data={"conflict_resolution": conflict, **more},
                                    files={"file": ("a.json", json.dumps({**export(did), **carries}).encode())}))


async def by_stored_bundle(w, did, conflict, carries={}, **more):
    return came(await w.client.post(f"/api/v1/bundles/{await stored(w, did, **carries)}/restore", headers=w.person["owner"],
                                    json={"conflict_resolution": conflict, **more}))


async def by_fork(w, did, conflict="rename"):
    return came(await w.client.post(f"/api/v1/bundles/{await stored(w, did)}/fork", headers=w.person["owner"], json={}))


async def by_an_agents_fork(w, did, conflict="rename"):
    return came(await w.client.post(f"/api/v1/agents/bundles/{await stored(w, did)}/fork", json={},
                                    headers={"Authorization": f"Bearer {await token(w, w.mine)}"}))


FILES = [by_agent_import, by_upload, by_export_file, by_stored_bundle]
FORKS = [by_fork, by_an_agents_fork]


def called(way):
    return way.__name__


# ── a new agent has a DID of this registry ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("way,conflict", [(way, mode) for way in FILES for mode in ("skip", "rename", "overwrite")] +
                         [(way, "rename") for way in FORKS], ids=lambda v: v if isinstance(v, str) else called(v))
async def test_an_agent_from_a_file_gets_a_did_of_this_registry(w, way, conflict):
    """Whatever the file calls it, and in every mode: nobody holds the name here, so there is nothing to replace or to skip."""
    before, wrong, made = await everything(w), {}, []
    for kind, name in NAMES.items():
        did = name()
        got = await way(w, did, conflict)
        form = re.compile(r"did:cos:here\.example:[0-9a-f-]{36}") if way is by_agent_import and kind == "a did:cos agent" else FRESH
        if not (got.ok and form.fullmatch(got.did or "") and did in got.said and got.did in got.said and await agent(w, did) is None
                and (await agent(w, got.did))["creator_developer_id"] == w.ids["owner"]):
            wrong[kind] = vars(got)
        made.append(got.did)
    assert wrong == {} and len(set(made)) == len(NAMES)
    after = await everything(w)
    assert len(after[0]) == len(before[0]) + len(NAMES)                          # one row each, and no other was touched
    assert [r for r in after[0] if r["did"] not in made] == before[0]
    assert [c for c in after[1] if c["agent_did"] not in made] == before[1]
    for c in (c for c in after[1] if c["agent_did"] in made):                    # the card speaks of the same agent
        assert (c["card_data"]["did"], c["card_data"]["humanReadableId"]) == (c["agent_did"], c["agent_did"])


async def test_its_credentials_sign_it_in_under_that_did(w):
    for way in (by_agent_import, by_upload):
        got = await way(w, NAMES["an agent of another registry"](), "skip")
        r = await sign_in(w, got.client_id, got.secret)
        assert r.status_code == 200, r.text
        assert (await who(w, r.json()["access_token"])).json() == {"did": got.did}


async def test_the_status_in_a_file_is_not_read(w):
    for status in ("suspended", "revoked", "anything"):
        file = export(some())
        file["agent"]["status"] = status
        got = came(await w.client.post("/api/v1/agents/import", headers=w.person["owner"], json={"export_data": file}))
        assert got.ok and (await agent(w, got.did))["status"] == "active"
        assert (await sign_in(w, got.client_id, got.secret)).status_code == 200


async def test_a_clone_is_a_new_agent_too(w):
    old = await stands(w, some("did:cos:{}"))
    for source, form in ((w.mine, FRESH), (old, re.compile(r"did:cos:here\.example:[0-9a-f-]{36}"))):
        got = came(await w.client.post(f"/api/v1/agents/{source}/clone", headers=w.person["owner"]))
        assert got.ok and form.fullmatch(got.did) and (await agent(w, got.did))["creator_developer_id"] == w.ids["owner"]
        cloned = w.emitter.of_type("AgentCloned")[-1]
        assert (cloned["aggregate_id"], cloned["data"]["original_did"]) == (got.did, source)


async def test_a_template_becomes_an_agent_without_a_word_about_its_name(w):
    got = await by_upload(w, "did:template:weather", "skip")
    assert got.ok and FRESH.fullmatch(got.did) and got.said == ""


async def test_the_check_before_an_import_says_what_will_come_of_it(w):
    before = await everything(w)
    for kind, name in NAMES.items():
        did = name()
        r = await w.client.post("/api/v1/agents/import/validate", headers=w.person["owner"], json={"export_data": export(did)})
        d = r.json()
        assert (d["success"], d["agent_did"]) == (True, None), kind                                  # its DID is given when it is imported
        assert any(did in s and "a DID given by this registry" in s for s in d["warnings"]), kind
    own = await by_agent_import(w, w.mine, "overwrite", dry_run=True)
    assert (own.ok, own.did, own.client_id, own.secret) == (True, w.mine, None, None)
    assert "Overwriting existing agent" in own.said and f"{w.mine} keeps its credentials" in own.said
    assert await everything(w) == before


@pytest.mark.parametrize("did", [None, "", "  ", 7, {"a": 1}], ids=["none", "empty", "blank", "number", "object"])
async def test_a_file_whose_agent_has_no_name_is_refused(w, did):
    before = await everything(w)
    for conflict in ("skip", "rename", "overwrite"):
        got = await by_agent_import(w, did, conflict)
        assert (got.ok, got.did) == (False, None) and "has to be a text that names an agent" in got.said
    assert await everything(w) == before


async def test_what_the_database_does_not_take_is_said_without_its_words(w):
    """A capability whose name is no text: the insert fails, nothing is kept, and the answer carries no statement of the database."""
    before = await everything(w)
    r = await w.client.post("/api/v1/agents/import", headers=w.person["owner"], json={
        "export_data": {**export(some()), "capabilities": [{"name": {"a": 1}}]}})
    got = came(r)
    assert (got.ok, got.did) == (False, None) and "did not take the data. Nothing was imported." in got.said
    assert "INSERT" not in r.text and "asyncpg" not in r.text
    assert await everything(w) == before


# ── a DID that stands here ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("way", FILES, ids=called)
async def test_ones_own_agent_is_replaced_under_its_did_and_keeps_its_credentials(w, way):
    old, runs = await agent(w, w.mine), await token(w, w.mine)
    got = await way(w, w.mine, "overwrite")
    assert (got.ok, got.did, got.secret) == (True, w.mine, None) and got.client_id in (None, old["client_id"])
    assert (await sign_in(w, old["client_id"], SECRET)).status_code == 200 == (await who(w, runs)).status_code
    assert len(await rows(w, "SELECT 1 FROM agents WHERE did = :d", d=w.mine)) == 1
    reset, = re.findall(r"keeps its credentials: .* \(POST (/\S+)\)", got.said)                    # a new secret comes from where the answer says
    assert (await w.client.post(reset, headers=w.person["owner"], json={"password": "another"})).status_code == 403
    new = (await w.client.post(reset, headers=w.person["owner"], json={"password": PASSWORD})).json()
    assert (await sign_in(w, new["client_id"], new["client_secret"])).status_code == 200
    assert (await sign_in(w, old["client_id"], SECRET)).status_code == 401 == (await who(w, runs)).status_code


async def test_a_restore_says_which_of_its_agents_it_replaced(w, monkeypatch):
    from agentvault_registry.background_tasks import leader

    class Redis(dict):
        """What a restore asks of it, for an answer that is asked for again."""
        async def set(self, key, value, ex=None):
            self[key] = value

        async def get(self, key):
            return dict.get(self, key)
    redis, bundle = Redis(), await stored(w, w.mine, some())

    async def get_redis():
        return redis
    monkeypatch.setattr(leader, "get_redis", get_redis)
    first, again = [(await w.client.post(f"/api/v1/bundles/{bundle}/restore", headers={**w.person["owner"], "Idempotency-Key": "once"},
                                         json={"conflict_resolution": "overwrite"})).json()["produced_agents"] for _ in range(2)]
    kept, made = first
    assert (kept["did"], kept["replaced"], kept["client_secret"], kept["client_id"]) == (w.mine, True, None, (await agent(w, w.mine))["client_id"])
    assert made["replaced"] is False and (await sign_in(w, made["client_id"], made["client_secret"])).status_code == 200
    assert again == [kept, {**made, "client_secret": "[REDACTED on replay]"}] and len(redis) == 1


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_nothing_is_written_for_a_did_that_is_not_to_be_replaced(w, way):
    """Another developer's agent and another registry's are nobody's to replace, whatever the mode; "skip" replaces none at all; and the
    rows without a sign-in are not replaced by the developer who made them either."""
    own = [await stands(w, NAMES[kind]()) for kind in KEPT_HERE + LEDGERS]
    own.append(await stands(w, some("did:theprotocol:peer.example:{}"), is_federated_mirror=True))
    cases = [(d, c) for d in (w.theirs, await mirrored(w)) for c in ("skip", "overwrite")]
    cases += [(w.mine, "skip")] + [(d, c) for d in own for c in ("skip", "overwrite")]
    before, wrong = await everything(w), []
    for did, conflict in cases:
        got = await way(w, did, conflict)
        if got.ok or got.did or got.secret or did not in got.said or await everything(w) != before:
            wrong.append((did, conflict, vars(got)))
    assert wrong == []


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_beside_one_that_stands_here_comes_a_new_one(w, way):
    for did in (w.mine, w.theirs, await mirrored(w), await stands(w, NAMES["an organization's treasury"]())):
        before = await everything(w)
        got = await way(w, did, "rename")
        assert got.ok and FRESH.fullmatch(got.did) and did in got.said
        after = await everything(w)
        assert [r for r in after[0] if r["did"] != got.did] == before[0] and [c for c in after[1] if c["agent_did"] != got.did] == before[1]


@pytest.mark.parametrize("conflict", ["skip", "rename", "overwrite"])
async def test_the_mode_mirror_is_refused(w, conflict):
    foreign, template = some("did:theprotocol:peer.example:{}"), "did:template:weather"
    before = await everything(w)
    for way in (by_upload, by_export_file, by_stored_bundle):
        for did in (foreign, w.mine, template):
            got = await way(w, did, conflict, mode="mirror")
            assert (got.ok, got.did) == (False, None) and "known here through the federation" in got.said
    assert await everything(w) == before and await rows(w, "SELECT * FROM bundle_installations") == [
        r for r in await rows(w, "SELECT * FROM bundle_installations") if r["mode"] == "copy"]


async def test_a_restore_says_why_it_skipped_an_agent(w):
    stands_here, mirrors = "already exists", "this registry already holds that DID for another agent"
    for did, why in ((w.mine, stands_here), (w.theirs, stands_here), (await mirrored(w), mirrors)):
        assert (await by_upload(w, did, "skip")).said == f"Skipped {did} ({why})"


async def test_a_bundle_of_several_agents_answers_for_each(w):
    foreign = some("did:theprotocol:peer.example:{}")
    r = await w.client.post("/api/v1/bundles/restore-from-upload", headers=w.person["owner"], data={"conflict_resolution": "overwrite"},
                            files={"file": ("a.tpb", tpb(w.mine, w.theirs, foreign))})
    d = r.json()
    first, second = d["produced_agents"]
    assert first["did"] == w.mine and FRESH.fullmatch(second["did"])
    assert [s.split(" ")[0] for s in d["warnings"]] == [w.mine, "Skipped", foreign] and w.theirs in d["warnings"][1]


# ── what a replacement changes ───────────────────────────────────────────────────────────────────────────────────

COLUMNS = """SELECT column_name AS name, udt_name AS kind, character_maximum_length AS longest,
                    is_nullable = 'YES' OR column_default IS NOT NULL AS fills_itself, coalesce(column_default, '') LIKE 'nextval%' AS counted
             FROM information_schema.columns WHERE table_schema = 'public' AND table_name = :t ORDER BY ordinal_position"""
RULES = """SELECT a.attname AS name, pg_get_constraintdef(c.oid) AS rule FROM pg_constraint c
           JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
           WHERE c.contype = 'c' AND c.conrelid::regclass::text = :t"""
LINKS = """SELECT c.conrelid::regclass::text AS holder, a.attname AS name, c.confrelid::regclass::text AS target, b.attname AS key
           FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
                                JOIN pg_attribute b ON b.attrelid = c.confrelid AND b.attnum = c.confkey[1]
           WHERE c.contype = 'f' AND cardinality(c.conkey) = 1"""
DAYS = itertools.count()
OWNERS = {"capabilities": "agent_capabilities", "endpoints": "agent_endpoints", "tags": "agent_tags", "versions": "agent_versions",
          "pipelines": "agent_pipelines"}
BROUGHT = {"capabilities": [{"name": "brought"}], "endpoints": [{"path": "/brought", "method": "GET"}], "tags": ["brought"],
           "versions": [{"version": "9.9.9"}], "pipelines": [{"pipeline_name": "brought"}],
           "agent_card": {"name": "brought", "description": "brought", "federation_metadata": {"source_registry": "spiffe://peer.example/x"}}}
READS = {by_agent_import: {"capabilities", "endpoints", "tags", "versions", "agent_card"}, by_export_file: set(),   # its `agent` alone is read
         by_upload: {"capabilities", "endpoints", "tags", "pipelines", "agent_card"}}
READS[by_stored_bundle] = READS[by_upload]


async def filled(s, table, every=True, **given):
    """One row of `table` with something in every column, as the database's own catalogue names them, and the rows it points at (those
    with what they cannot do without)."""
    links = {r["name"]: r for r in (await s.execute(text(LINKS))).mappings().all() if r["holder"] == table}
    rules = {r["name"]: r["rule"] for r in (await s.execute(text(RULES), {"t": table})).mappings().all()}
    row = dict(given)
    for c in (await s.execute(text(COLUMNS), {"t": table})).mappings().all():
        name, kind = c["name"], c["kind"]
        if name in row or c["counted"] or c["fills_itself"] and not every:
            continue
        if name in links:
            if links[name]["target"] != table:
                row[name] = (await filled(s, links[name]["target"], every=False))[links[name]["key"]]
        elif kind in ("varchar", "text", "bpchar"):
            row[name] = (re.findall(r"'([^']+)'::", rules.get(name, "")) or [("x" + uuid.uuid4().hex)[:min(c["longest"] or 33, 33)]])[0]
        elif kind in ("int2", "int4", "int8", "numeric", "float4", "float8"):
            bounds = sorted(int(n) for n in re.findall(r"[<>=] \(?(\d+)", rules.get(name, "")))
            row[name] = min(max(3, *bounds[:1]), *bounds[1:]) if bounds[1:] else max(3, *bounds) if bounds else 3
        elif kind == "bool":
            row[name] = True
        elif kind in ("timestamptz", "timestamp"):
            row[name] = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc if kind == "timestamptz" else None)
        elif kind == "date":
            row[name] = dt.date(2026, 1, 1) + dt.timedelta(days=next(DAYS))        # another one each time: a table may hold one row a day
        elif kind in ("json", "jsonb"):
            row[name] = '{"a": 1}'
        elif kind == "uuid":
            row[name] = uuid.uuid4()
        elif kind in ("_text", "_varchar"):
            row[name] = ["x"]
        else:
            raise AssertionError(f"{table}.{name}: no value for a column of the kind {kind}")
    kinds = {c["name"]: c["kind"] for c in (await s.execute(text(COLUMNS), {"t": table})).mappings().all()}
    values = ", ".join(f"CAST(:{n} AS {kinds[n]})" for n in row)
    return dict((await s.execute(text(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({values}) RETURNING *"), row)).mappings().one())


async def with_a_history(w):
    """An agent of the owner's with a value in every column of its row and of its card, and a row in every table that hangs on an agent."""
    async with w.mk() as s:
        made = await filled(s, "agents", did=some(), hashed_client_secret=w.secret, creator_developer_id=w.ids["owner"], status="active",
                            enforcement_status="active", is_federated_mirror=False)
        await filled(s, "agent_cards", agent_did=made["did"], developer_id=w.ids["owner"])
        hanging = {}
        for r in (await s.execute(text(LINKS))).mappings().all():
            if r["target"] == "agents":
                hanging.setdefault(r["holder"], {})[r["name"]] = made[r["key"]]
        for table in sorted(hanging):
            await filled(s, table, **hanging[table])
        await s.commit()
    return made["did"], hanging


async def in_use(w, did):
    """Versions and pipelines of this agent beside the ones it has: {table: {what it is called: its row}}."""
    async with w.mk() as s:
        made = {}
        for name, table, called_by, more in (("old", "agent_versions", "version", {"is_current": False}), ("unsaid", "agent_versions", "version", {"is_current": None}),
                                             ("deployed", "agent_versions", "version", {"is_current": False}),
                                             ("old", "agent_pipelines", "pipeline_name", {}), ("deployed", "agent_pipelines", "pipeline_name", {})):
            made.setdefault(table, {})[name] = await filled(s, table, **{"agent_did": did, called_by: name, **more})
        await filled(s, "agent_deployments", agent_did=did, version_id=made["agent_versions"]["deployed"]["id"],
                     pipeline_id=made["agent_pipelines"]["deployed"]["id"])
        await s.commit()
    return made


async def all_of_it(w, did, hanging):
    """{table: its rows of this agent}, and the one row of `agents` and of `agent_cards`."""
    found = {t: await rows(w, f"SELECT * FROM {t} WHERE {' OR '.join(f'{n} = :{n}' for n in at)} ORDER BY 1", **at) for t, at in hanging.items()}
    return found, await agent(w, did), (await rows(w, "SELECT * FROM agent_cards WHERE agent_did = :d", d=did))[0]


def differ(before, after):
    return {k for k in before if before[k] != after[k]}


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_a_replacement_changes_the_owners_part_and_nothing_else(w, way):
    """Every column and every table as the database names them, so a new one is compared here without a change to this test."""
    did, hanging = await with_a_history(w)
    beside = await with_a_history(w)
    await in_use(w, beside[0])
    others = await all_of_it(w, *beside)
    assert set(OWNERS.values()) < set(hanging) and len(hanging) > 15
    tables, row, its_card = await all_of_it(w, did, hanging)
    assert all(tables.values()) and None not in row.values()                        # something stands in each
    got = await way(w, did, "overwrite", carries=BROUGHT)
    assert got.ok and got.did == did, got.said
    tables_now, row_now, card_now = await all_of_it(w, did, hanging)
    assert row_now == row
    replaced = {OWNERS[part] for part in READS[way] & set(OWNERS)}
    for table in hanging:
        if table in replaced:
            new = [r for r in tables_now[table] if r not in tables[table]]
            assert new and all("brought" in str(r) or "9.9.9" in str(r) for r in new), table
            assert [r for r in tables_now[table] if r not in new] == (tables[table] if table == "agent_versions" else []), table      # the current one
        else:
            assert tables_now[table] == tables[table], table
    if "agent_card" in READS[way]:
        assert differ(its_card, card_now) == {"name", "description", "card_data", "updated_at"}
        assert card_now["name"] == ("brought" if way is by_agent_import else "x") and "federation_metadata" not in card_now["card_data"]
    else:
        assert card_now == its_card
    assert await all_of_it(w, *beside) == others


WROTE = {"federation_metadata": {"spiffe_id": "spiffe://here.example/agent/x", "mtls_enabled": True, "origin_registry_name": "Here"},
         "flare": {"tier": "sentinel"}, "last_pulled_at": "2026-01-02T03:04:05Z", "last_pulled_etag": "e"}


@pytest.mark.parametrize("way", [by_agent_import, by_upload, by_stored_bundle], ids=called)
async def test_the_card_keeps_what_the_registry_wrote_on_it(w, way):
    """A new card takes none of it from a file either."""
    stood = {"did": w.mine, "humanReadableId": "its/own", "name": "it", "description": "old", "url": "https://old.example/a2a", "tags": ["old"], **WROTE}
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_cards SET card_data = CAST(:c AS JSONB) WHERE agent_did = :d"), {"c": json.dumps(stood), "d": w.mine})
        await s.commit()
    file = {"name": "brought", "description": "brought", "url": "https://brought.example/a2a", "humanReadableId": "brought/it", **{k: "brought" for k in WROTE}}
    whole = way is not by_agent_import                                                 # a bundle carries the whole card, an export a few of its fields
    assert (await way(w, w.mine, "overwrite", carries={"agent_card": file})).ok
    now, = await rows(w, "SELECT * FROM agent_cards WHERE agent_did = :d", d=w.mine)
    assert {k: now["card_data"].get(k) for k in WROTE} == WROTE and (now["card_data"]["did"], now["card_data"]["humanReadableId"]) == (w.mine, "its/own")
    assert (now["description"], now["card_data"]["description"], now["card_data"]["url"]) == ("brought", "brought", file["url"] if whole else stood["url"])
    assert now["card_data"].get("tags") == (None if whole else ["old"])
    made = await way(w, some(), "skip", carries={"agent_card": file})
    new, = await rows(w, "SELECT * FROM agent_cards WHERE agent_did = :d", d=made.did)
    assert not set(WROTE) & set(new["card_data"]) and (new["card_data"]["did"], new["card_data"]["humanReadableId"]) == (made.did, made.did)
    async with w.mk() as s:                                                            # a card that says nothing yet is this agent's too
        await s.execute(text("UPDATE agent_cards SET card_data = '{}' WHERE agent_did = :d"), {"d": w.mine})
        await s.commit()
    assert (await way(w, w.mine, "overwrite", carries={"agent_card": file})).ok
    now, = await rows(w, "SELECT * FROM agent_cards WHERE agent_did = :d", d=w.mine)
    assert (now["card_data"]["did"], now["card_data"]["humanReadableId"], now["card_data"]["name"]) == (
        w.mine, w.mine, "brought" if way is by_agent_import else "x") and not set(WROTE) & set(now["card_data"])


@pytest.mark.parametrize("way", [by_agent_import, by_upload, by_stored_bundle], ids=called)
async def test_what_the_registry_writes_on_the_card_meanwhile_is_not_lost(w, way):
    """An enrollment that writes the agent's SPIFFE ID on its card while the import is on its way."""
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_cards SET card_data = card_data || CAST(:c AS JSONB) WHERE agent_did = :d"), {
            "c": json.dumps({"federation_metadata": WROTE["federation_metadata"]}), "d": w.mine})
        asked = asyncio.create_task(way(w, w.mine, "overwrite", carries={"agent_card": {"name": "brought", "description": "brought"}}))
        await asyncio.sleep(0.5)
        waits = not asked.done()
        await s.commit()
    assert (await asyncio.wait_for(asked, 30)).ok and waits
    now, = await rows(w, "SELECT * FROM agent_cards WHERE agent_did = :d", d=w.mine)
    assert (now["description"], now["card_data"]["federation_metadata"]) == ("brought", WROTE["federation_metadata"])


async def test_a_bundle_without_a_name_leaves_the_agents_name(w):
    for way in (by_upload, by_stored_bundle):
        assert (await way(w, w.mine, "overwrite", carries={"name": None, "agent_card": {"description": "brought"}})).ok
        now, = await rows(w, "SELECT name, description, card_data FROM agent_cards WHERE agent_did = :d", d=w.mine)
        assert (now["name"], now["card_data"]["name"], now["description"]) == ("it", "it", "brought")


async def test_the_versions_in_use_stay(w):
    did, hanging = await with_a_history(w)
    made = (await in_use(w, did))["agent_versions"]
    current, = await rows(w, "SELECT * FROM agent_versions WHERE agent_did = :d AND is_current", d=did)
    deployments = await rows(w, "SELECT * FROM agent_deployments WHERE agent_did = :d ORDER BY id", d=did)
    brought = [{"version": v, "changelog": "brought"} for v in ("9.9.9", "deployed", current["version"], "old")]
    got = await by_agent_import(w, did, "overwrite", carries={"versions": brought})
    assert got.ok, got.said
    now = {r["version"]: r for r in await rows(w, "SELECT * FROM agent_versions WHERE agent_did = :d", d=did)}
    assert set(now) == {"9.9.9", "deployed", current["version"], "old"}
    assert now["deployed"] == made["deployed"] and now[current["version"]] == current
    assert now["old"]["changelog"] == "brought" and now["old"]["id"] != made["old"]["id"]
    assert [v for v in now if f"Version {v} stays as it is" in got.said] == [v for v in now if v in ("deployed", current["version"])]
    assert got.counts["versions_imported"] == 2
    assert await rows(w, "SELECT * FROM agent_deployments WHERE agent_did = :d ORDER BY id", d=did) == deployments


@pytest.mark.parametrize("way", [by_upload, by_stored_bundle], ids=called)
async def test_the_pipelines_in_use_stay(w, way):
    """One the bundle carries is written over in place, one it does not carry is switched off where a deployment names it, else it goes."""
    async def now(did):
        return {r["pipeline_name"]: r for r in await rows(w, "SELECT * FROM agent_pipelines WHERE agent_did = :d", d=did)}
    for carried in ([], [{"pipeline_name": "brought"}], [{"pipeline_name": "deployed", "pipeline_config": {"brought": 1}, "trigger_type": "webhook"}]):
        did = await stands(w, some())
        made = (await in_use(w, did))["agent_pipelines"]
        deployments = await rows(w, "SELECT * FROM agent_deployments WHERE agent_did = :d", d=did)
        got = await way(w, did, "overwrite", carries={"pipelines": carried})
        assert got.ok, got.said
        after, names = await now(did), {p["pipeline_name"] for p in carried}
        assert set(after) == names | {"deployed"} and after["deployed"]["id"] == made["deployed"]["id"]
        if "deployed" in names:
            assert (after["deployed"]["pipeline_config"], after["deployed"]["trigger_type"], after["deployed"]["is_active"]) == ({"brought": 1}, "webhook", True)
        else:
            assert differ(made["deployed"], after["deployed"]) == {"is_active", "updated_at"} and after["deployed"]["is_active"] is False
        assert await rows(w, "SELECT * FROM agent_deployments WHERE agent_did = :d", d=did) == deployments


async def test_a_pipeline_keeps_its_webhook_secret_while_its_address_is_the_same(w):
    """As the route that changes a pipeline keeps it."""
    did, here, there = await stands(w, some()), "https://hooks.example/a", "https://hooks.example/b"
    for address, same in ((here, False), (here, True), (there, False), (None, False), (None, True)):
        before = await rows(w, "SELECT webhook_secret FROM agent_pipelines WHERE agent_did = :d", d=did)
        assert (await by_upload(w, did, "overwrite", carries={"pipelines": [{"pipeline_name": "p", "webhook_url": address}]})).ok
        now, = await rows(w, "SELECT webhook_url, webhook_secret FROM agent_pipelines WHERE agent_did = :d", d=did)
        assert now["webhook_url"] == address and (before == [{"webhook_secret": now["webhook_secret"]}]) is same


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_a_new_agent_gets_every_part_the_file_carries(w, way):
    got = await way(w, some(), "skip", carries=BROUGHT)
    assert got.ok, got.said
    found = {part: len(await rows(w, f"SELECT 1 FROM {table} WHERE agent_did = :d", d=got.did)) for part, table in OWNERS.items()}
    assert found == {part: int(part in READS[way]) for part in OWNERS}


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_what_the_file_does_not_carry_stays(w, way):
    did, hanging = await with_a_history(w)
    before = await all_of_it(w, did, hanging)
    assert (await way(w, did, "overwrite")).ok
    assert await all_of_it(w, did, hanging) == before


async def test_an_empty_list_in_the_file_empties_the_part(w):
    for way in (by_agent_import, by_upload, by_stored_bundle):
        did, hanging = await with_a_history(w)
        assert (await way(w, did, "overwrite", carries={"tags": [], "endpoints": []})).ok
        tables, _, _ = await all_of_it(w, did, hanging)
        assert [len(tables[t]) for t in ("agent_tags", "agent_endpoints", "agent_capabilities")] == [0, 0, 1], called(way)


async def test_pipelines_are_left_alone_when_they_were_not_asked_for(w):
    for way in (by_upload, by_stored_bundle):
        did, hanging = await with_a_history(w)
        before, _, _ = await all_of_it(w, did, hanging)
        assert (await way(w, did, "overwrite", carries=BROUGHT, include_cicd=False)).ok
        after, _, _ = await all_of_it(w, did, hanging)
        assert after["agent_pipelines"] == before["agent_pipelines"] and after["agent_tags"] != before["agent_tags"]


@pytest.mark.parametrize("way", [by_agent_import, by_upload, by_stored_bundle], ids=called)
async def test_a_public_key_in_the_file_is_a_new_agents_alone(w, way):
    key = {"kty": "EC", "crv": "P-256", "x": "x", "y": "y"}
    for stood in ({"kty": "OKP"}, None):
        did = await stands(w, some(), public_key_jwk=stood)
        file = {"agent": {"did": did, "name": "x", "public_key_jwk": key}} if way is by_agent_import else {"public_key_jwk": key}
        assert (await way(w, did, "overwrite", carries=file)).ok and (await agent(w, did))["public_key_jwk"] == stood
        made = await way(w, did, "rename", carries=file)
        assert (await agent(w, made.did))["public_key_jwk"] == key


STOPPED = [("suspended", "suspended"), ("suspended", "active"), ("revoked", "active"), ("active", "suspended"), ("active", "revoked"),
           ("inactive", "active")]


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_an_agent_that_is_not_active_is_not_replaced(w, way):
    stopped = {(s, e): await stands(w, some(), status=s, enforcement_status=e) for s, e in STOPPED}
    before, wrong = await everything(w), []
    for (status, enforcement), did in stopped.items():
        answers = [await way(w, did, "overwrite", carries=BROUGHT)]
        if way is by_agent_import:
            answers.append(await way(w, did, "overwrite", dry_run=True))
        said = f"it is {status if status != 'active' else enforcement} here. Import it as a new agent (\"rename\"), or ask an administrator"
        wrong += [(status, enforcement, vars(a)) for a in answers if a.ok or a.did or a.secret or said not in a.said]
    assert wrong == [] and await everything(w) == before
    for did in stopped.values():                                                  # beside it comes a new one, as the answer says
        got = await way(w, did, "rename")
        assert got.ok and FRESH.fullmatch(got.did)


@pytest.mark.parametrize("way", FILES, ids=called)
async def test_a_suspension_that_comes_while_an_agent_is_replaced_counts(w, way):
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET status = 'suspended' WHERE did = :d"), {"d": w.mine})
        asked = asyncio.create_task(way(w, w.mine, "overwrite"))
        await asyncio.sleep(0.5)
        waits = not asked.done()
        await s.commit()
    before = await everything(w)
    got = await asyncio.wait_for(asked, 30)
    assert waits and not got.ok and "it is suspended here" in got.said and await everything(w) == before


async def is_held(w, did):
    """Whether somebody's transaction holds this agent's row, so that a write to it would wait."""
    async with w.mk() as s:
        try:
            await s.execute(text("SELECT 1 FROM agents WHERE did = :d FOR UPDATE NOWAIT"), {"d": did})
        except DBAPIError as e:
            assert "could not obtain lock" in str(e)
            return True
    return False


def asks(s, w, did):
    """The question both imports ask, with a bound for what never answers."""
    return asyncio.wait_for(agent_replacement.standing(s, did, w.ids["owner"]), 30)


async def test_an_import_holds_the_row_of_an_agent_of_ones_own_and_no_other(w):
    others = [w.theirs, *[await stands(w, NAMES[kind](), by="stranger") for kind in KEPT_HERE]]
    for did, held in [(w.mine, True), *((d, False) for d in others)]:
        async with w.mk() as s:
            found = await asks(s, w, did)
            assert (found.did, await is_held(w, did)) == (did, held)
        assert not await is_held(w, did)


@pytest.mark.parametrize("way", [None, *FILES], ids=lambda v: called(v) if v else "the question itself")
async def test_an_agent_that_changes_hands_while_an_import_asks_for_it_is_not_ones_own(w, way):
    """And nobody waits for the import after that: the row it had waited for is given back at once."""
    async with w.mk() as theirs, w.mk() as s:
        await theirs.execute(text("UPDATE agents SET creator_developer_id = :o WHERE did = :d"), {"o": w.ids["stranger"], "d": w.mine})
        asked = asyncio.create_task(way(w, w.mine, "overwrite") if way else asks(s, w, w.mine))
        await asyncio.sleep(0.5)
        waits = not asked.done()
        await theirs.commit()
        before = await everything(w)
        got = await asyncio.wait_for(asked, 30)
        assert waits and await everything(w) == before
        if way:
            assert not got.ok and re.search("owned by another developer|not owned by you", got.said), got.said
        else:
            assert (got.creator_developer_id, await is_held(w, w.mine)) == (w.ids["stranger"], False)


async def test_an_agent_that_changed_hands_before_an_import_holds_it_is_not_held(w):
    class Session:
        """The import's own session; the agent changes hands between its first statement and its second."""
        asked = 0

        async def execute(self, *a, **k):
            self.asked += 1
            if self.asked == 2:
                async with w.mk() as theirs:
                    await theirs.execute(text("UPDATE agents SET creator_developer_id = :o WHERE did = :d"), {"o": w.ids["stranger"], "d": w.mine})
                    await theirs.commit()
            return await s.execute(*a, **k)

        def begin_nested(self):
            return s.begin_nested()
    async with w.mk() as s:
        found = await asks(Session(), w, w.mine)
        assert (found.creator_developer_id, await is_held(w, w.mine)) == (w.ids["stranger"], False)


async def test_an_agent_that_goes_while_an_import_asks_for_it_stands_here_no_more(w):
    async with w.mk() as theirs, w.mk() as s:
        await theirs.execute(text("DELETE FROM agents WHERE did = :d"), {"d": w.mine})
        asked = asyncio.create_task(asks(s, w, w.mine))
        await asyncio.sleep(0.5)
        waits = not asked.done()
        await theirs.commit()
        assert waits and await asyncio.wait_for(asked, 30) is None


# A rule the database of a registry can hold: no name of an account of the ledger or of a wallet, and a client id as an import gives it to a new
# agent only beside a DID as this registry gives it out.
RULE = """ALTER TABLE agents ADD CONSTRAINT agents_did_form CHECK (did ~ '^did:' AND did !~* '^teg:|^did:teg:|teg_system|^did:theprotocol:[^:]*_at_'
    AND (client_id !~ '^agent_[0-9a-f]{8}$' OR did ~ ('^did:(theprotocol|cos):(here[.]example:)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}'
    || '(-[0-9a-f]{12})?)(_(clone|imported)_[0-9]{14})*$')))"""


async def test_every_way_in_keeps_a_rule_on_the_names(w):
    older = [await stands(w, did, client_id=f"agent-{uuid.uuid4().hex[:16]}") for did in (
        "did:theprotocol:echo-service", f"did:cos:{uuid.uuid4().hex}", NAMES["a did:wba agent"](), some("did:cos:{}"))]
    async with w.mk() as s:
        await s.execute(text(RULE))
        await s.commit()
    try:
        for way in FILES:
            for did in older:
                got = await way(w, did, "overwrite", carries=BROUGHT)
                assert (got.ok, got.did) == (True, did), got.said
                assert (await sign_in(w, (await agent(w, did))["client_id"], SECRET)).status_code == 200
        for way, modes in [(way, ("skip", "rename", "overwrite")) for way in FILES] + [(way, ("rename",)) for way in FORKS]:
            for kind, name in NAMES.items():
                for conflict in modes:
                    got = await way(w, name(), conflict)
                    assert got.ok, (called(way), kind, conflict, got.said)
        for source in (w.mine, older[3]):
            assert came(await w.client.post(f"/api/v1/agents/{source}/clone", headers=w.person["owner"])).ok
    finally:
        async with w.mk() as s:
            await s.execute(text("ALTER TABLE agents DROP CONSTRAINT agents_did_form"))
            await s.commit()


# ── who signs in ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
async def silent(w):
    """One row of each kind without a sign-in, made by the owner, each with a secret we know: {kind: DID}."""
    kinds = {kind: await stands(w, NAMES[kind]()) for kind in KEPT_HERE + LEDGERS}
    kinds["the mirror of an agent"] = await stands(w, some("did:theprotocol:peer.example:{}"), is_federated_mirror=True)
    return kinds


async def test_a_row_without_a_sign_in_gets_no_token_and_no_credentials(w, silent):
    ways = {
        "the sign-in": (lambda a: sign_in(w, a["client_id"], SECRET), 403, "does not sign in here"),
        "its owner's session": (lambda a: w.client.post(f"/api/v1/developers/me/agents/{a['did']}/session-token", headers=w.person["owner"]), 403,
                                "No token is minted"),
        "its owner's reset": (lambda a: w.client.post(f"/api/v1/onboard/agents/{a['did']}/reset-credentials", headers=w.person["owner"],
                                                      json={"password": PASSWORD}), 409, "Cannot reset credentials"),
        "an administrator's rotation": (lambda a: w.client.post(f"/api/v1/admin/agents/{a['did']}/rotate-credentials", headers=w.person["admin"]), 409,
                                        "Cannot rotate credentials"),
    }
    before, wrong = await everything(w), []
    for kind, did in silent.items():
        for way, (ask, status, words) in ways.items():
            r = await ask(await agent(w, did))
            if r.status_code != status or words not in r.text or "access_token" in r.text or "client_secret\"" in r.text:
                wrong.append((kind, way, r.status_code, r.text[:200]))
    assert wrong == [] and await everything(w) == before
    for way, (ask, _, _) in ways.items():                                         # the same four for an agent
        assert (await ask(await agent(w, w.mine))).status_code == 200, way


async def test_a_wrong_secret_is_told_nothing_of_it(w, silent):
    for did in (*silent.values(), w.mine):
        r = await sign_in(w, (await agent(w, did))["client_id"], "another secret")
        assert (r.status_code, r.json()["detail"]) == (401, "Invalid client credentials")


async def test_a_token_that_runs_is_refused_and_the_registrys_own_act_goes_on(w, silent):
    from agentvault_registry.services.exchange_service import _gateway_bearer
    assert (await who(w, await token(w, w.mine))).json() == {"did": w.mine}
    for kind, did in silent.items():
        row = SimpleNamespace(**await agent(w, did))
        for claims in ({}, {"act": {"sub": "agent:somebody"}}, {"act": {"sub": f"dev:{w.ids['owner']}"}}, {"act": "service:exchange-gateway"}):
            r = await who(w, security.create_access_token(data=security.agent_token_claims(row, **claims)))
            assert r.status_code == 401 and "Agent token refused" in r.text, (kind, claims)
        r = await who(w, _gateway_bearer(row, "a repatriation"))                  # as the exchange sends what its gateway holds for others
        # V0688 88-LN: the gateway's act speaks for the gateway's row only; the other kept accounts are refused with it too
        assert (r.status_code == 200 and r.json() == {"did": did}) if kind == "an exchange's gateway" else r.status_code == 401, kind


# ── who pays ─────────────────────────────────────────────────────────────────────────────────────────────────────

CALLS = {   # a person's calls that name the agent that pays: the path and the body, for the payer `did`
    "a batch of transfers": lambda w, did: ("/api/v1/teg/batch-transfer", {"transfers": [{"from": did, "to": w.theirs, "amount": "5"}]}),
    "a batch of transactions": lambda w, did: ("/api/v1/teg/transactions/batch", {"transactions": [{"from": did, "to": w.theirs, "amount": "5"}]}),
    "a pipeline template": lambda w, did: (f"/api/v1/pipeline-templates/{w.template}/purchase", {"buyer_did": did}),
    "a flare": lambda w, did: ("/api/v1/flare-shop/purchase", {"tier": "sentinel", "buyer_agent_did": did, "target_agent_did": w.mine}),
    "a bond": lambda w, did: (f"/api/v1/developers/me/agents/{w.mine}/reputation-bond", {"funder_did": did}),
    "a listing": lambda w, did: ("/api/v1/agora/listings", {"organization_id": w.org, "symbol": "ACME", "total_shares": 100, "ipo_float": 10,
                                                            "ipo_price": "1", "funding_agent_did": did}),
}
WHO_ELSE = {"a batch of transfers": ["admin"], "a batch of transactions": ["admin"]}      # an administrator's batch may name anybody's agent


@pytest.fixture
async def ledger(w, monkeypatch):
    """What the calls above ask of the ledger, which says yes to everything: [(where, the body)]."""
    from agentvault_registry import event_emitter
    from agentvault_registry.routers import agent_cicd, exchange, flare_shop, reputation_bond, teg_integration, teg_transactions
    from agentvault_registry.services import agent_cicd_service, exchange_service
    asked = []

    def answer(request):
        asked.append((request.url.path, json.loads(request.content or b"{}")))
        return httpx.Response(200, json={"transaction_id": f"t-{len(asked)}", "status": "ok", "access_token": "t"})

    async def transfer(*, transfer_request, current_agent, **_):
        asked.append(("a transfer", {"from_did": current_agent.did, "amount": transfer_request.amount}))
        return {"transaction_id": "t", "fee_amount": "0"}
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(teg_integration, "transfer_teg_tokens", transfer)                    # the rail of every transfer, as the batch calls it
    for module in (agent_cicd_service, exchange_service, event_emitter):
        monkeypatch.setattr(module, "get_event_emitter", lambda: w.emitter)
    monkeypatch.setenv("FLARE_LOCAL_PURCHASE_ENABLED", "true")
    w.app.include_router(teg_transactions.router, prefix="/api/v1/teg")
    w.app.include_router(agent_cicd.router, prefix="/api/v1")
    w.app.include_router(exchange.router, prefix="/api/v1/agora")
    w.app.include_router(flare_shop.router)
    w.app.include_router(reputation_bond.router)
    w.org, w.template = str(uuid.uuid4()), str(uuid.uuid4())
    async with w.mk() as s:
        s.add(models.Organization(id=w.org, name="Acme", slug=f"acme-{uuid.uuid4().hex[:8]}", owner_id=w.ids["owner"]))
        await filled(s, "pipeline_templates", every=False, id=w.template, price_teg=5, template_config="{}", author_did=None)
        await s.commit()
    return asked


async def whole(w):
    """Every table of the database, how many rows it has and what they say: equal before and after means that nothing was written."""
    async with w.mk() as s:
        tables = (await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"))).scalars().all()
        return {t: tuple((await s.execute(text(f'SELECT count(*), md5(string_agg(t::text, chr(10) ORDER BY t::text)) FROM "{t}" t'))).first())
                for t in tables}


def post(w, call, did, person="owner"):
    path, body = CALLS[call](w, did)
    return w.client.post(path, json=body, headers=w.person[person])


def paid(r):
    """Whether a call was carried out: a batch answers 200 and says it for each of its transfers."""
    return r.status_code in (200, 201) and r.json().get("succeeded", 1) == 1


@pytest.mark.parametrize("call", CALLS)
async def test_an_account_the_registry_keeps_pays_for_no_call_of_a_person(w, ledger, call):
    for kind in KEPT_HERE:
        theirs = await stands(w, NAMES[kind](), by="stranger", organization_id=w.org)      # an organization's, for one who leads it but did not make it
        mine = await stands(w, NAMES[kind]())
        before = await whole(w)
        for did, person in [(mine, "owner"), (theirs, "owner"), *((mine, p) for p in WHO_ELSE.get(call, []))]:
            r = await post(w, call, did, person)
            assert not paid(r), (kind, person, r.text)
            if did == mine:
                assert "moves through the registry's own acts" in r.text and r.status_code == (200 if call in WHO_ELSE else 403), (kind, r.text)
        assert await whole(w) == before and ledger == [], kind
    payer = await stands(w, some())
    r = await post(w, call, payer)                                                        # an agent of the same person's pays as before
    assert paid(r), r.text
    assert payer in [body.get("from_did") or body.get("source_agent_id") for _, body in ledger]


async def test_such_an_account_is_given_no_flare_and_no_bond(w, ledger):
    payer = await stands(w, some())
    for kind in KEPT_HERE:
        did = await stands(w, NAMES[kind]())
        before = await whole(w)
        for path, body in (("/api/v1/flare-shop/purchase", {"tier": "sentinel", "buyer_agent_did": payer, "target_agent_did": did}),
                           (f"/api/v1/developers/me/agents/{did}/reputation-bond", {"funder_did": payer})):
            r = await w.client.post(path, json=body, headers=w.person["owner"])
            assert r.status_code == 403 and "moves through the registry's own acts" in r.text, (kind, path, r.text)
        assert await whole(w) == before and ledger == [], kind


async def offered(w, author):
    """The template is this agent's work, so its price goes to them."""
    async with w.mk() as s:
        await s.execute(text("UPDATE pipeline_templates SET author_did = :d"), {"d": author})
        await s.commit()


def payments(ledger):
    return [body for path, body in ledger if path.endswith(("/token/transfer", "/treasury/receive"))]


async def test_a_template_is_bought_with_an_agent_of_ones_own(w, ledger):
    """A member runs the pipelines of their organization's agents, and its owner those of the members'. Each buys with their own."""
    async with w.mk() as s:
        s.add(models.OrganizationMember(id=str(uuid.uuid4()), organization_id=w.org, developer_id=w.ids["stranger"], role="member"))
        await s.commit()
    owners, members = await stands(w, some(), organization_id=w.org), await stands(w, some(), by="stranger", organization_id=w.org)
    await offered(w, w.theirs)
    before = await whole(w)
    for did, person in ((owners, "stranger"), (members, "owner")):
        r = await post(w, "a pipeline template", did, person)
        assert r.status_code == 403 and "has to be" not in r.text and "must be one of your own agents" in r.text, r.text
    assert await whole(w) == before and ledger == []
    for did, person in ((owners, "stranger"), (members, "owner")):
        r = await w.client.post(f"/api/v1/agents/{did}/pipelines", json={"pipeline_name": "build", "pipeline_config": {}}, headers=w.person[person])
        assert r.status_code == 200, r.text
    r = await post(w, "a pipeline template", owners)
    assert paid(r), r.text
    assert [p["receiver_agent_id"] for p in payments(ledger)] == [w.theirs]
    assert [p["buyer_did"] for p in await rows(w, "SELECT buyer_did FROM pipeline_purchases")] == [owners]


@pytest.mark.parametrize("policy,wider", [({"max_per_tx": 4}, {"max_per_tx": 5}),
                                          ({"allowed_currencies": ["ELSE"]}, {"allowed_currencies": ["ELSE", "HERE"]}),
                                          ({"counterparty_mode": "allowlist", "counterparty_allow": ["did:else"]}, {"counterparty_mode": "any"})],
                         ids=["the amount", "the currency", "who is paid"])
async def test_a_template_is_bought_within_what_the_agent_may_spend(w, ledger, monkeypatch, policy, wider):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    monkeypatch.setenv("FRAME_CURRENCY", "HERE")
    payer = await stands(w, some())
    await offered(w, w.theirs)

    async def may(**what):
        async with w.mk() as s:
            await s.execute(text("DELETE FROM agent_spend_policies"))
            await filled(s, "agent_spend_policies", every=False, agent_did=payer, **what)
            await s.commit()
    await may(**policy)
    r = await post(w, "a pipeline template", payer)
    assert r.status_code == 403 and "spend policy" in r.text, r.text
    assert ledger == [] and await rows(w, "SELECT 1 FROM pipeline_purchases") == []
    await offered(w, payer)                                                               # its own work costs it nothing, so nothing is asked
    r = await post(w, "a pipeline template", payer)
    assert paid(r) and ledger == [], r.text
    async with w.mk() as s:
        await s.execute(text("DELETE FROM pipeline_purchases"))
        await s.commit()
    await offered(w, w.theirs)
    await may(**wider)
    r = await post(w, "a pipeline template", payer)
    assert paid(r) and [p["receiver_agent_id"] for p in payments(ledger)] == [w.theirs], r.text


async def test_an_agent_spends_from_no_account_the_registry_keeps(w, monkeypatch):
    """An agent that was spawned without a wallet of its own spends its parent's (services/spawn_anchor), where the parent is an agent."""
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)

    async def child(parent):
        did = await stands(w, some())
        async with w.mk() as s:
            await filled(s, "agent_capability_tokens", every=False, issuer_agent_did=parent, holder_agent_did=did, status="active",
                         caveats=json.dumps({"birth": True, "anchored": True}), expires_at=later)
            await s.commit()
        return did

    async def purse(did, parent):
        request = SimpleNamespace(state=SimpleNamespace(ironkey_capability={"issuer_did": parent, "caveats": {"anchored": True}}), url=None)
        async with w.mk() as s:
            acting = (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
            pays, name = await spawn_anchor.resolve_spend_purse_agent(s, acting, request)
            return pays.did, name
    for kind in [None, *KEPT_HERE]:
        parent = await stands(w, NAMES[kind]()) if kind else w.mine
        one = await child(parent)
        two = await child(one)
        for did, by in ((one, parent), (two, one)):
            assert await purse(did, by) == ((parent, parent) if kind is None else (did, did)), kind


# ── the ledger ───────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_ledger_is_asked_in_an_agents_name_only(w, monkeypatch):
    from agentvault_registry.routers import teg_integration as teg
    asked = []

    def ledger(request):
        asked.append(json.loads(request.content)["agent_id"])
        return httpx.Response(200, json={"access_token": "t", "expires_in": 900})
    real = httpx.AsyncClient
    monkeypatch.setattr(teg.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(ledger)))
    monkeypatch.setattr(teg, "_teg_token_cache", {})
    for kind in LEDGERS:
        teg._teg_token_cache[7] = ("a token from before", dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))
        with pytest.raises(HTTPException) as e:
            await teg.get_teg_token_for_agent(7, NAMES[kind]())
        assert (e.value.status_code, asked) == (403, []), kind
    teg._teg_token_cache.clear()
    kinds = [kind for kind in NAMES if kind not in LEDGERS and kind != "no DID at all"]
    names = []
    for number, kind in enumerate(kinds):
        names.append(name := NAMES[kind]())
        if kind in KEPT_HERE:
            # V0688 88-LN: an account the registry keeps itself is asked for only by a caller that says what for (tests/test_token_door_purpose_v0688.py)
            with pytest.raises(HTTPException) as e:
                await teg.get_teg_token_for_agent(number, name)
            assert e.value.status_code == 403, kind
            assert await teg.get_teg_token_for_agent(number, name, purpose=teg.TOKEN_FOR_REGISTRY_ACT) == "t", kind
        else:
            assert await teg.get_teg_token_for_agent(number, name) == "t", kind
    assert asked == names


# ── the rows the registry sets up itself ─────────────────────────────────────────────────────────────────────────

async def organization(w):
    slug, org = f"org-{uuid.uuid4().hex[:8]}", str(uuid.uuid4())
    async with w.mk() as s:
        s.add(models.Organization(id=org, name=slug, slug=slug, owner_id=w.ids["owner"]))
        await s.commit()
    return org, f"did:theprotocol:orgtreasury-{slug}"


def treasury(w, org):
    return w.client.post(f"/api/v1/organizations/{org}/treasury", headers=w.person["owner"])


async def test_an_organizations_treasury_is_set_up_over_no_other_row(w):
    org, did = await organization(w)
    held = await stands(w, did, by="stranger", client_id=f"agent_{uuid.uuid4().hex[:8]}")
    before = await everything(w)
    r = await treasury(w, org)
    assert r.status_code == 409 and "held by an agent that is not its treasury" in r.text
    assert await everything(w) == before
    assert await rows(w, "SELECT treasury_agent_did FROM organizations WHERE id = :o", o=org) == [{"treasury_agent_did": None}]
    async with w.mk() as s:                                                       # the name is free again
        await s.execute(text("DELETE FROM agent_cards WHERE agent_did = :d"), {"d": held})
        await s.execute(text("DELETE FROM agents WHERE did = :d"), {"d": held})
        await s.commit()
    r = await treasury(w, org)
    assert r.status_code == 201, r.text
    made = await agent(w, did)
    assert made["client_id"].startswith("orgtreasury-") and identifiers.no_sign_in(SimpleNamespace(**made))
    async with w.mk() as s:                                                       # a first try that stopped half way: its own row is taken
        await s.execute(text("UPDATE organizations SET treasury_agent_did = NULL WHERE id = :o"), {"o": org})
        await s.commit()
    assert (await treasury(w, org)).status_code in (200, 201) and await agent(w, did) == made


async def test_the_exchanges_gateway_is_set_up_over_no_other_row(w, monkeypatch):
    from agentvault_registry.services import exchange_passport as passport
    did = NAMES["an exchange's gateway"]()
    monkeypatch.setattr(passport, "GATEWAY_DID", did)
    monkeypatch.setattr(passport, "GATEWAY_DEV_ID", w.ids["admin"])
    monkeypatch.setattr(passport, "_EAGER_FED_ENABLED", False)
    for client_id in (f"agent_{uuid.uuid4().hex[:8]}", f"agent-{uuid.uuid4().hex[:16]}"):
        await stands(w, did, client_id=client_id)
        before = await everything(w)
        async with w.mk() as s:
            with pytest.raises(passport.PassportError) as e:
                await passport.ensure_gateway(s)
        assert e.value.status_code == 503 and await everything(w) == before
        async with w.mk() as s:
            await s.execute(text("DELETE FROM agent_cards WHERE agent_did = :d"), {"d": did})
            await s.execute(text("DELETE FROM agents WHERE did = :d"), {"d": did})
            await s.commit()
    for _ in range(2):                                                            # made once, and found again
        async with w.mk() as s:
            assert await passport.ensure_gateway(s) == did
    made, = await rows(w, "SELECT * FROM agents WHERE did = :d", d=did)
    assert made["client_id"].startswith("agora-gateway-") and identifiers.no_sign_in(SimpleNamespace(**made))


# ── names from other networks ────────────────────────────────────────────────────────────────────────────────────

async def test_a_token_exchange_is_for_an_agents_name(w, monkeypatch):
    from decimal import Decimal

    from agentvault_registry.routers import oauth_federation as oauth
    peer = oauth.TrustEntry(registry_name="peer", registry_url="https://peer.example", issuer="peer", jwks_uri="https://peer.example/jwks",
                            client_id="peer", client_secret="s", allowed_operations=["token_exchange", "teg:transfer:execute"],
                            max_amount=Decimal(5), source="db")

    async def trusted(db):
        return [peer]

    async def verified(token, **k):
        return {"sub": token, "jti": uuid.uuid4().hex}
    monkeypatch.setattr(oauth, "_require_oauth_federation_enabled", trusted)
    monkeypatch.setattr(oauth, "verify_peer_token", verified)

    async def exchange(did):
        async with w.mk() as s:
            return await oauth.exchange_token(oauth.TokenExchangeRequest(
                grant_type="urn:ietf:params:oauth:grant-type:token-exchange", subject_token=did,
                subject_token_type="urn:ietf:params:oauth:token-type:access_token", client_id="peer", client_secret="s"), db=s)
    for kind in LEDGERS + KEPT_HERE:
        did = NAMES[kind]()
        with pytest.raises(HTTPException) as e:
            await exchange(did)
        assert e.value.status_code == 400, kind
    assert await rows(w, "SELECT 1 FROM oauth_token_exchanges") == []
    for kind in ("an agent of another registry", "a did:cos agent"):
        assert (await exchange(NAMES[kind]())).access_token, kind
