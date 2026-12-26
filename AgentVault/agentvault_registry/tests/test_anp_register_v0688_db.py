"""V0688 ANP-KEY: the registration of a did:wba name by a request signed with its key, on a REAL Postgres (services/anp_registration, the route).

- a new name is read from its own DID document, the signature must verify with a key the document lists, and the row keeps that key: four columns of
  `agents` (the key, its DID URL, the document's SHA-256, when it was read). The registry's own signing key (`public_key_jwk`) is not touched;
- a name that keeps a key is answered from that key and nothing is read from the network: another key, or the same key under another id, is refused;
- an existing did:wba row that keeps no key gets one only through the same proof against its document; an inactive row gets none;
- a did:wba name matches only a did:wba row: no did:theprotocol: or did:cos: row of the same text is ever its row;
- every refusal writes nothing; two registrations of one name at once leave one row, with one of the keys;
- the schema is the one the migrations build, with the database rule `agents_did_form` installed.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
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
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models, security  # noqa: E402
from agentvault_registry.services import anp_enrollment, anp_registration  # noqa: E402
from agentvault_registry.services import anp_request_proof as rp  # noqa: E402
from agentvault_registry.services.anp_refusal import AnpRefused  # noqa: E402
from agentvault_registry.services.anp_registration import Profile, RequestParts, register_did_wba  # noqa: E402
from agentvault_registry.services.did_document_fetch import FetchedDocument  # noqa: E402
from tests import _anp_support as support  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
NETLOC = "registry.example.test"
PATH = "/api/v1/anp/register"
TARGET = f"https://{NETLOC}{PATH}"
RULE = """ALTER TABLE agents ADD CONSTRAINT agents_did_form CHECK (did ~ '^did:' AND did !~* '^teg:|^did:teg:|teg_system|^did:theprotocol:[^:]*_at_'
    AND (client_id !~ '^agent_[0-9a-f]{8}$' OR did ~ ('^did:(theprotocol|cos):(here[.]example:)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}'
    || '(-[0-9a-f]{12})?)(_(clone|imported)_[0-9]{14})*$')))"""

_MIGRATED = False


def _run_alembic(*steps):
    code = textwrap.dedent(f"""
        from alembic.config import Config
        from alembic import command
        c = Config()
        c.set_main_option("script_location", {str(ALEMBIC)!r})
        for how, to in {steps!r}:
            getattr(command, how)(c, to)
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=DB), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


def _migrate_once():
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
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=DB), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    _run_alembic(("upgrade", "head"))
    _MIGRATED = True


class Store:
    """The nonce store (Redis) in memory."""

    def __init__(self):
        self.kept = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kept:
            return None
        self.kept[key] = value
        return True


class Net:
    """What the registry would read from the network: the documents by name, and every read it made."""

    def __init__(self):
        self.docs = {}
        self.asked = []
        self.pause = 0.0
        self.during = None                              # something that happens to the database while a read is under way

    def serve(self, did, document):
        self.docs[did] = json.dumps(document).encode()

    async def fetch(self, name):
        self.asked.append(name.did)
        if self.pause:
            await asyncio.sleep(self.pause)
        if self.during is not None:
            await self.during()
        body = self.docs[name.did]
        return FetchedDocument(body=body, sha256=hashlib.sha256(body).hexdigest(), content_type="application/json")


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry.core import secret_hash
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import anp_discovery
    _migrate_once()
    salt = secret_hash.bcrypt.gensalt
    monkeypatch.setattr(secret_hash.bcrypt, "gensalt", lambda: salt(4))
    monkeypatch.setattr(shared_limiter, "enabled", False)
    net, store, emitter, teg = Net(), Store(), StrictEmitter(), []

    async def have():
        return store

    async def profile(did):
        teg.append(did)
    monkeypatch.setattr(rp, "_redis", have)
    monkeypatch.setattr(anp_enrollment, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(anp_enrollment, "_create_teg_profile", profile)
    engine = create_async_engine(DB, pool_size=8)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    counted, hosts = [], []

    async def count(source, host):
        counted.append(source)
        hosts.append(host)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(anp_discovery.router, prefix="/api/v1")

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    monkeypatch.setattr(anp_discovery, "own_netlocs", lambda: [NETLOC])
    monkeypatch.setattr(anp_registration, "count_fetch", count)

    async def route_fetch(name, **kw):
        return await net.fetch(name)
    monkeypatch.setattr(anp_registration, "fetch_did_document", route_fetch)
    w = SimpleNamespace(mk=mk, net=net, store=store, emitter=emitter, teg=teg, counted=counted, hosts=hosts, app=app, engine=engine,
                        client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("100.64.0.9", 1)), base_url="https://registry.example.test"))
    async with mk() as s:
        await s.execute(text("TRUNCATE developers, agent_cards RESTART IDENTITY CASCADE"))
        await s.execute(text("ALTER TABLE agents DROP CONSTRAINT IF EXISTS agents_did_form"))
        await s.execute(text(RULE))
        s.add(models.Developer(name="system", email="system@test.local", hashed_password=security.hash_password("pw"), is_verified=True, is_admin=True))
        await s.commit()
    yield w
    await w.client.aclose()
    async with mk() as s:
        await s.execute(text("ALTER TABLE agents DROP CONSTRAINT IF EXISTS agents_did_form"))
        await s.commit()
    await asyncio.sleep(0)
    await engine.dispose()


# ── helpers ───────────────────────────────────────────────────────────────────────────────────────────────

def fresh(path="agents:one", host=None):
    return f"did:wba:{host or 'n' + uuid.uuid4().hex[:10] + '.example.test'}" + (":" + path if path else "")


async def rows(w, sql, **p):
    async with w.mk() as s:
        return [dict(r) for r in (await s.execute(text(sql), p)).mappings().all()]


async def row(w, did):
    found = await rows(w, "SELECT * FROM agents WHERE did = :d", d=did)
    return found[0] if found else None


async def everything(w):
    agents = await rows(w, "SELECT * FROM agents ORDER BY id")
    return [{k: v for k, v in r.items() if k != "last_active_at"} for r in agents], await rows(w, "SELECT * FROM agent_cards ORDER BY id")


def parts(headers, body=b"", target_path=PATH, query=""):
    return RequestParts(method="POST", path=target_path, query=query, body=body, signature_input=(headers["Signature-Input"],),
                        signature=(headers["Signature"],), digest=(headers["Content-Digest"],) if "Content-Digest" in headers else ())


async def register(w, key, did, *, key_id=None, body=b"", profile=None, source="ip:1", net=None, **sign):
    headers = support.sign_request(key, key_id or did + "#key-1", target_uri=TARGET, body=body, **sign)
    async with w.mk() as db:
        return await register_did_wba(db, parts(headers, body), profile or Profile(), netlocs=[NETLOC], source=source,
                                      fetch=(net or w.net).fetch, count=lambda s, h: _counted(w, s, h))


async def _counted(w, source, host=None):
    w.counted.append(source)
    w.hosts.append(host)


async def refuses(w, key, did, status, **kw):
    with pytest.raises(AnpRefused) as caught:
        await register(w, key, did, **kw)
    assert caught.value.status == status, (caught.value.status, caught.value.sentence)
    return caught.value.sentence


async def stands(w, did, status="active", **more):
    async with w.mk() as s:
        s.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex}", hashed_client_secret="x", status=status, creator_developer_id=1, **more))
        await s.flush()
        s.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=did, name="it", description="", is_active=True,
                               card_data={"did": did, "name": "it"}))
        await s.commit()
    return did


KEY, OTHER = support.Ed25519PrivateKey.generate(), support.Ed25519PrivateKey.generate()


# ── a new name ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["naked", "path", "e1"])
async def test_a_new_name_is_read_proved_and_its_key_is_kept(w, kind):
    host = "n" + uuid.uuid4().hex[:10] + ".example.test"
    did = {"naked": f"did:wba:{host}", "path": f"did:wba:{host}:team:one", "e1": support.e1_did(host, ["user", "alice"], KEY)}[kind]
    document = support.did_document(did, KEY)
    w.net.serve(did, support.with_proof(document, KEY) if kind == "e1" else document)
    got = await register(w, KEY, did, profile=Profile("Alpha", "the first", ["a", "b"]))
    await asyncio.sleep(0)
    assert (got.is_new, got.name, got.agent.did, got.agent.status) == (True, "Alpha", did, "active")
    made = await row(w, did)
    assert made["anp_key_jwk"] == {"kty": "OKP", "crv": "Ed25519", "x": support.b64url(support.public_bytes(KEY))}
    assert (made["anp_key_id"], made["anp_doc_sha256"]) == (did + "#key-1", hashlib.sha256(w.net.docs[did]).hexdigest())
    assert made["anp_doc_read_at"] is not None and made["public_key_jwk"] is None and made["client_id"].startswith("agent-")
    cards = await rows(w, "SELECT * FROM agent_cards WHERE agent_did = :d", d=did)
    assert len(cards) == 1 and cards[0]["name"] == "Alpha" and cards[0]["card_data"]["auto_enrolled"] is True
    assert w.teg == [did] and w.counted == ["ip:1"] and w.net.asked == [did]
    event = w.emitter.assert_received("AgentAutoEnrolled", key=f"agent_auto_enrolled:{did}")
    assert event["data"]["anp_key_id"] == did + "#key-1" and event["data"]["anp_doc_sha256"] == made["anp_doc_sha256"]


async def test_a_key_in_the_jwk_form_is_kept_the_same_way_and_the_default_name_comes_from_the_did(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY, form="jwk"))
    got = await register(w, KEY, did)
    assert got.is_new and got.name == "External Agent (" + did.split(":", 2)[2] + ")"
    assert (await row(w, did))["anp_key_jwk"]["x"] == support.b64url(support.public_bytes(KEY))


async def test_a_body_is_signed_with_the_request_and_names_the_card(w):
    did, body = fresh(), json.dumps({"name": "Zed", "capabilities": ["x"]}).encode()
    w.net.serve(did, support.did_document(did, KEY))
    got = await register(w, KEY, did, body=body, profile=Profile("Zed", None, ["x"]))
    assert got.name == "Zed"
    assert (await rows(w, "SELECT name FROM agent_cards WHERE agent_did = :d", d=did))[0]["name"] == "Zed"


# ── a name that keeps a key ───────────────────────────────────────────────────────────────────────────────

async def test_a_name_that_keeps_a_key_is_answered_from_it_and_nothing_is_read(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    await register(w, KEY, did)
    before, reads, counts = await everything(w), list(w.net.asked), list(w.counted)
    w.net.docs[did] = b"this is no document any more"                                              # the host changed, the registry does not look
    again = await register(w, KEY, did)
    assert (again.is_new, again.agent.did) == (False, did) and "already registered" in again.message
    assert await everything(w) == before and w.net.asked == reads and w.counted == counts           # nothing written, read or counted


async def test_another_key_or_another_id_is_refused_for_a_name_that_keeps_one_and_the_document_is_not_asked_again(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    await register(w, KEY, did)
    before, reads = await everything(w), list(w.net.asked)
    w.net.serve(did, support.did_document(did, OTHER))                                             # the document now lists another key
    assert "kept" in await refuses(w, OTHER, did, 401)
    assert "kept" in await refuses(w, KEY, did, 401, key_id=did + "#key-2")                       # the kept key under another id
    assert "does not verify" in await refuses(w, OTHER, did, 401, key_id=did + "#key-1")
    assert await everything(w) == before and w.net.asked == reads


async def test_a_request_is_taken_once(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    headers = support.sign_request(KEY, did + "#key-1", target_uri=TARGET)
    async with w.mk() as db:
        await register_did_wba(db, parts(headers), Profile(), netlocs=[NETLOC], source="ip:1", fetch=w.net.fetch, count=lambda s, h: _counted(w, s, h))
    for _ in range(2):                                                                             # the same headers again: a replay, from a kept key
        async with w.mk() as db:
            with pytest.raises(AnpRefused) as caught:
                await register_did_wba(db, parts(headers), Profile(), netlocs=[NETLOC], source="ip:1", fetch=w.net.fetch,
                                       count=lambda s, h: _counted(w, s, h))
        assert caught.value.status == 401 and "nonce" in caught.value.sentence


async def test_a_replay_of_a_request_for_a_new_name_is_refused_before_anything_is_written(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    headers = support.sign_request(KEY, did + "#key-1", target_uri=TARGET)
    await rp.claim_nonce(did + "#key-1", headers["Signature-Input"].split('nonce="')[1].split('"')[0])      # this request was taken already
    async with w.mk() as db:
        with pytest.raises(AnpRefused) as caught:
            await register_did_wba(db, parts(headers), Profile(), netlocs=[NETLOC], source="ip:1", fetch=w.net.fetch, count=lambda s, h: _counted(w, s, h))
    assert caught.value.status == 401 and "nonce" in caught.value.sentence and await row(w, did) is None


# ── an existing did:wba row that keeps no key ─────────────────────────────────────────────────────────────

async def test_a_row_without_a_kept_key_gets_one_only_through_the_full_proof(w):
    did = fresh()
    own = {"kty": "OKP", "crv": "Ed25519", "x": "the-registrys-own-signing-key"}
    await stands(w, did, public_key_jwk=own)
    w.net.serve(did, support.did_document(did, KEY))
    before_cards = await rows(w, "SELECT * FROM agent_cards")
    await refuses(w, OTHER, did, 401)                                                              # a key the document does not list: refused
    assert (await row(w, did))["anp_key_jwk"] is None and (await row(w, did))["anp_key_id"] is None
    got = await register(w, KEY, did)
    assert (got.is_new, got.agent.did) == (False, did) and "kept" in got.message
    now = await row(w, did)
    assert now["anp_key_jwk"]["x"] == support.b64url(support.public_bytes(KEY)) and now["anp_key_id"] == did + "#key-1"
    assert now["anp_doc_sha256"] == hashlib.sha256(w.net.docs[did]).hexdigest() and now["anp_doc_read_at"] is not None
    assert now["public_key_jwk"] == own and await rows(w, "SELECT * FROM agent_cards") == before_cards
    assert len(await rows(w, "SELECT 1 FROM agents WHERE did = :d", d=did)) == 1
    await refuses(w, OTHER, did, 401)                                                              # and now it keeps one: no other key takes it
    assert "kept" in await refuses(w, OTHER, did, 401, key_id=did + "#key-1")


@pytest.mark.parametrize("status", ["suspended", "revoked"])
async def test_a_row_that_is_not_active_gets_no_key_and_the_host_is_not_asked(w, status):
    did = fresh()
    await stands(w, did, status=status)
    w.net.serve(did, support.did_document(did, KEY))
    await refuses(w, KEY, did, 403)
    assert (await row(w, did))["anp_key_jwk"] is None and w.net.asked == [] and w.counted == []


async def test_a_keyless_row_is_checked_like_a_new_name(w):
    did = fresh()
    await stands(w, did)
    for change in ({"deactivated": True}, {"id": did + "x"}):
        w.net.serve(did, {**support.did_document(did, KEY), **change})
        await refuses(w, KEY, did, 422)
    w.net.serve(did, {**support.did_document(did, KEY), "authentication": []})
    await refuses(w, KEY, did, 401)
    assert (await row(w, did))["anp_key_jwk"] is None


async def test_an_account_suspended_while_its_document_is_read_gets_no_key(w):
    did = fresh()
    await stands(w, did)
    w.net.serve(did, support.did_document(did, KEY))

    async def suspend():
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET status = 'suspended' WHERE did = :d"), {"d": did})
            await s.commit()
    w.net.during = suspend
    assert "not active" in await refuses(w, KEY, did, 403)
    now = await row(w, did)
    assert now["status"] == "suspended" and now["anp_key_id"] is None and now["anp_key_jwk"] is None


async def test_a_key_that_another_registration_wrote_after_the_last_look_is_not_written_over(w, monkeypatch):
    did = fresh()
    await stands(w, did)
    w.net.serve(did, support.did_document(did, KEY))
    other_jwk = {"kty": "OKP", "crv": "Ed25519", "x": support.b64url(support.public_bytes(OTHER))}
    original, looks = anp_registration._row, {"n": 0}

    async def stale(db, wanted):
        looks["n"] += 1
        found = await original(db, wanted)
        if looks["n"] == 2:                                   # the look after the read: a competitor writes its key right behind it
            async with w.mk() as s:
                await s.execute(text("UPDATE agents SET anp_key_id = :k, anp_key_jwk = CAST(:j AS json) WHERE did = :d"),
                                {"k": did + "#key-1", "j": json.dumps(other_jwk), "d": did})
                await s.commit()
        return found
    monkeypatch.setattr(anp_registration, "_row", stale)
    assert "another key" in await refuses(w, KEY, did, 401)
    assert (await row(w, did))["anp_key_jwk"] == other_jwk


# ── a did:wba name is not a native name ──────────────────────────────────────────────────────────────────

async def test_a_did_wba_name_matches_only_a_did_wba_row(w):
    host = "n" + uuid.uuid4().hex[:10] + ".example.test"
    wba = f"did:wba:{host}:agents:one"
    native = [f"did:theprotocol:{host}:agents:one", f"did:cos:{host}:agents:one"]
    jwk = {"kty": "OKP", "crv": "Ed25519", "x": support.b64url(support.public_bytes(KEY))}
    for did in native:                                                                              # rows of the other methods that keep this very key
        await stands(w, did, anp_key_jwk=jwk, anp_key_id=wba + "#key-1", anp_doc_sha256="0" * 64)
    natives_before = await rows(w, "SELECT * FROM agents WHERE did = ANY(:d) ORDER BY id", d=native)
    cards_before = await rows(w, "SELECT * FROM agent_cards WHERE agent_did = ANY(:d) ORDER BY id", d=native)
    w.net.serve(wba, support.did_document(wba, KEY))
    got = await register(w, KEY, wba)
    assert got.is_new and got.agent.did == wba and w.net.asked == [wba]                              # it was a new name: the document was read
    assert await rows(w, "SELECT * FROM agents WHERE did = ANY(:d) ORDER BY id", d=native) == natives_before
    assert await rows(w, "SELECT * FROM agent_cards WHERE agent_did = ANY(:d) ORDER BY id", d=native) == cards_before


async def test_a_did_wba_request_that_fails_never_touches_a_native_row(w):
    host = "n" + uuid.uuid4().hex[:10] + ".example.test"
    native = await stands(w, f"did:theprotocol:{host}:agents:one")
    wba = f"did:wba:{host}:agents:one"
    w.net.serve(wba, support.did_document(wba, OTHER))
    before = await everything(w)
    await refuses(w, KEY, wba, 401)
    assert await everything(w) == before and (await row(w, native))["anp_key_id"] is None


# ── the names that are no agent's, and every refusal writes nothing ───────────────────────────────────────

@pytest.mark.parametrize("did,status", [
    ("did:theprotocol:here.example:6a0d642a9d6949fdaead009206eb1ae7", 403), ("did:cos:c119932b05214ad89d8a10ca41a8d680", 403),   # fixed names: an id made at collection differs per xdist worker ("did:key:z6Mkabcdefghijklmnop", 403),
    ("did:wba:x.example.test:teg_system_reserve", 403), ("did:wba:teg_system.example.test:one", 403),
    ("did:wba:Upper.example.test:one", 400), ("did:wba:127.0.0.1:one", 400), ("did:wba:example.test%3A8443:one", 400),
    ("did:wba:eu.theprotocol.cloud:agents:one", 403), ("did:wba:docs.eu.theprotocol.cloud", 403),
])
async def test_a_name_this_registry_does_not_enroll_is_refused_and_nothing_is_read_or_written(w, did, status):
    before = await everything(w)
    headers = support.sign_request(KEY, did + "#key-1", target_uri=TARGET)
    async with w.mk() as db:
        with pytest.raises(AnpRefused) as caught:
            await register_did_wba(db, parts(headers), Profile(), netlocs=["eu.theprotocol.cloud"], source="ip:1", fetch=w.net.fetch,
                                   count=lambda s, h: _counted(w, s, h))
    assert caught.value.status == status, caught.value.sentence
    assert await everything(w) == before and w.net.asked == [] and w.counted == [] and w.store.kept == {}


def _doc(**change):
    def make(did):
        return {**support.did_document(did, KEY), **change}
    return make


@pytest.mark.parametrize("make,status", [
    (lambda did: b"not json", 422), (lambda did: b'{"id":"x","id":"y"}', 422), (lambda did: _doc(id="did:wba:other.example.test")(did), 422),
    (_doc(deactivated=True), 422), (_doc(authentication=[]), 401), (_doc(**{"@context": ["https://example.test/c"]}), 422),
    (lambda did: {**support.did_document(did, OTHER)}, 401),                                       # the document lists another key than the signing one
])
async def test_a_document_that_does_not_prove_the_name_writes_nothing(w, make, status):
    did = fresh()
    served = make(did)
    if isinstance(served, bytes):
        w.net.docs[did] = served
    else:
        w.net.serve(did, served)
    before = await everything(w)
    await refuses(w, KEY, did, status)
    assert await everything(w) == before and w.store.kept == {}                                       # and the nonce was not spent


async def test_an_e1_name_needs_the_key_it_is_bound_to_and_a_proof(w):
    host = "n" + uuid.uuid4().hex[:10] + ".example.test"
    did = support.e1_did(host, ["user", "alice"], KEY)
    before = await everything(w)
    w.net.serve(did, support.did_document(did, KEY))                                                # no proof
    assert "proof" in await refuses(w, KEY, did, 422)
    forged = support.with_proof(support.did_document(did, OTHER), OTHER)                            # a proof by another key, and the key of that key
    w.net.serve(did, forged)
    await refuses(w, OTHER, did, 401)
    w.net.serve(did, support.with_proof(support.did_document(did, KEY), OTHER))                      # a proof that is not by the bound key
    await refuses(w, KEY, did, 422)
    assert await everything(w) == before


# ── two at once ───────────────────────────────────────────────────────────────────────────────────────────

async def test_two_registrations_of_one_name_at_once_leave_one_row(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    w.net.pause = 0.2
    a, b = await asyncio.gather(register(w, KEY, did), register(w, KEY, did))
    assert sorted([a.is_new, b.is_new]) == [False, True]
    assert len(await rows(w, "SELECT 1 FROM agents WHERE did = :d", d=did)) == 1
    assert len(await rows(w, "SELECT 1 FROM agent_cards WHERE agent_did = :d", d=did)) == 1


async def test_two_registrations_of_one_name_with_two_keys_leave_one_key(w):
    did = fresh()
    first, second = Net(), Net()
    first.serve(did, support.did_document(did, KEY))
    second.serve(did, support.did_document(did, OTHER))
    first.pause = second.pause = 0.2
    done = await asyncio.gather(register(w, KEY, did, net=first), register(w, OTHER, did, net=second), return_exceptions=True)
    wins = [d for d in done if not isinstance(d, Exception)]
    losses = [d for d in done if isinstance(d, AnpRefused)]
    assert len(wins) == 1 and len(losses) == 1 and losses[0].status == 401
    kept = (await row(w, did))["anp_key_jwk"]["x"]
    assert kept in (support.b64url(support.public_bytes(KEY)), support.b64url(support.public_bytes(OTHER)))
    assert len(await rows(w, "SELECT 1 FROM agents WHERE did = :d", d=did)) == 1


async def test_two_proofs_of_a_keyless_row_at_once_leave_one_key(w):
    did = fresh()
    await stands(w, did)
    first, second = Net(), Net()
    first.serve(did, support.did_document(did, KEY))
    second.serve(did, support.did_document(did, OTHER))
    first.pause = second.pause = 0.2
    done = await asyncio.gather(register(w, KEY, did, net=first), register(w, OTHER, did, net=second), return_exceptions=True)
    assert sum(isinstance(d, AnpRefused) and d.status == 401 for d in done) == 1 and sum(not isinstance(d, Exception) for d in done) == 1


# ── through the route ─────────────────────────────────────────────────────────────────────────────────────

async def post(w, headers, body=b"", **kw):
    h = {k: v for k, v in headers.items()}
    if body:
        h["Content-Type"] = "application/json"
    return await w.client.post("/api/v1/anp/register", content=body, headers=h, **kw)


async def test_the_route_registers_a_signed_request_and_answers_again_from_the_kept_key(w):
    did, body = fresh(), json.dumps({"name": "Route", "description": "d", "capabilities": ["c"]}).encode()
    w.net.serve(did, support.did_document(did, KEY))
    r = await post(w, support.sign_request(KEY, did + "#key-1", target_uri=TARGET, body=body), body)
    assert r.status_code == 200, r.text
    assert r.json() == {"agent_did": did, "status": "active", "name": "Route", "is_new": True, "message": r.json()["message"]}
    again = await post(w, support.sign_request(KEY, did + "#key-1", target_uri=TARGET))
    assert again.status_code == 200 and again.json()["is_new"] is False and again.json()["name"] == "Route" and w.net.asked == [did]


async def test_the_route_refuses_with_a_status_one_sentence_and_nothing_written(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    before = await everything(w)
    headers = support.sign_request(KEY, did + "#key-1", target_uri=TARGET)
    legacy = await w.client.post("/api/v1/anp/register", headers={"Authorization": f'DIDWba did="{did}", nonce="n", timestamp="t", signature="c2ln"'})
    assert legacy.status_code == 401 and "DIDWba" in legacy.json()["detail"] and legacy.headers["www-authenticate"] == "Signature"
    host = support.sign_request(KEY, did + "#key-1", target_uri="https://evil.example.test" + PATH)   # signed for the host it was sent to
    wrong = await post(w, host)
    assert wrong.status_code == 401 and "does not verify" in wrong.json()["detail"]
    query = await w.client.post("/api/v1/anp/register?x=1", headers=headers)                          # the query is part of the signed target
    assert query.status_code == 401
    assert await everything(w) == before and w.net.asked == [did] * 2
    ok = await post(w, headers)
    assert ok.status_code == 200
    replay = await post(w, headers)
    assert replay.status_code == 401 and "nonce" in replay.json()["detail"]
    for answer in (legacy, wrong, replay):                                                            # a fixed sentence: nothing the caller or a host sent
        assert "evil" not in answer.json()["detail"] and did not in answer.json()["detail"] and "127.0.0.1" not in answer.json()["detail"]


async def test_the_route_refuses_a_body_that_is_too_long_or_not_signed(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))
    big = json.dumps({"name": "x" * 121}).encode()
    r = await post(w, support.sign_request(KEY, did + "#key-1", target_uri=TARGET, body=big), big)
    assert r.status_code == 422
    plain = json.dumps({"name": "x"}).encode()
    unsigned = await post(w, support.sign_request(KEY, did + "#key-1", target_uri=TARGET), plain)      # a body the signature does not cover
    assert unsigned.status_code == 400
    assert await row(w, did) is None


# ── a card that holds the name without a row ──────────────────────────────────────────────────────────────

async def _only_the_card(w, did, *, active=True):
    await stands(w, did)
    async with w.mk() as s:
        await s.execute(text("DELETE FROM agents WHERE did = :d"), {"d": did})                     # an admin's hard delete keeps the card
        await s.execute(text("UPDATE agent_cards SET is_active = :a WHERE agent_did = :d"), {"a": active, "d": did})
        await s.commit()


@pytest.mark.parametrize("active", [True, False])
async def test_a_card_that_holds_the_name_without_a_row_is_refused_before_anything_is_read_counted_or_taken(w, active):
    did = fresh()
    await _only_the_card(w, did, active=active)
    assert await row(w, did) is None and len(await rows(w, "SELECT 1 FROM agent_cards WHERE agent_did = :d", d=did)) == 1
    w.net.serve(did, support.did_document(did, KEY))
    before = await everything(w)
    sentence = await refuses(w, KEY, did, 409)
    assert "card" in sentence and did not in sentence
    assert await everything(w) == before and w.net.asked == [] and w.counted == [] and w.store.kept == {}      # no read, no count, no nonce
    r = await post(w, support.sign_request(KEY, did + "#key-1", target_uri=TARGET))
    assert r.status_code == 409 and r.json()["detail"] == sentence


async def test_a_card_that_appears_while_the_document_is_read_is_the_same_refusal_and_leaves_no_half_made_row(w):
    did = fresh()
    w.net.serve(did, support.did_document(did, KEY))

    async def the_card_arrives():
        async with w.mk() as s:
            s.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=did, name="other", description="", is_active=True,
                                   card_data={"did": did, "name": "other"}))
            await s.commit()
    w.net.during = the_card_arrives
    sentence = await refuses(w, KEY, did, 409)
    assert "card" in sentence and did not in sentence
    assert await row(w, did) is None                                                                  # the row of the failed enrollment was rolled back
    assert [c["name"] for c in await rows(w, "SELECT name FROM agent_cards WHERE agent_did = :d", d=did)] == ["other"]
    w.emitter.assert_nothing_received()
    assert w.teg == []


# ── the count, as the route makes it ────────────────────────────────────────────────────────────────────

async def test_the_route_counts_an_ipv6_client_as_its_slash_64_and_a_read_against_the_names_host(w):
    host = "n" + uuid.uuid4().hex[:10] + ".example.test"
    did = f"did:wba:{host}:agents:one"
    w.net.serve(did, support.did_document(did, KEY))
    headers = {**support.sign_request(KEY, did + "#key-1", target_uri=TARGET), "X-Forwarded-For": "2001:db8:5:6:aaaa:bbbb:cccc:dddd"}
    r = await post(w, headers)
    assert r.status_code == 200
    assert w.counted == ["ip:2001:db8:5:6::/64"] and w.hosts == [host]


# ── the schema ────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_four_columns_are_nullable_and_the_migration_goes_both_ways_and_keeps_them(w):
    want = {"anp_key_jwk": "json", "anp_key_id": "character varying", "anp_doc_sha256": "character varying",
            "anp_doc_read_at": "timestamp with time zone"}

    async def columns():
        return {r["column_name"]: (r["data_type"], r["is_nullable"], r["column_default"]) for r in await rows(
            w, "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_name = 'agents' "
               "AND column_name LIKE 'anp\\_%'")}
    found = await columns()
    assert {k: v[0] for k, v in found.items()} == want and all(v[1:] == ("YES", None) for v in found.values())
    await w.engine.dispose()
    _run_alembic(("downgrade", "0325_guild_cross_root"))
    assert await columns() == found                                                                   # an older image ignores them: they stay
    version, = (r["version_num"] for r in await rows(w, "SELECT version_num FROM alembic_version"))
    assert version == "0325_guild_cross_root"
    _run_alembic(("upgrade", "head"))
    assert await columns() == found
