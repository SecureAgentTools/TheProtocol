"""V0674 74-X4 (order gwo_13bb8bdf93409bfdd597c031; DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.4, decided 2026-11-21 21:37Z): the
registry's half of the signed "my card changed" ping (services/directory_ping.py). The index's half (the /ping route, its door, the re-read and
the minute's limit) is the Directory's, tested in the stack's directory/tests/test_card_ping_v0674.py.

Pinned: DIRECTORY_CARD_PING_ENABLED is off by default and only a yes word turns it on; the ping is {kind, registry_name, card_etag, signed_at},
signed with the registry's CARD key (the key the card itself is signed with, kid "<spiffe_id>#<rotation_seq>"), and it verifies against the
key set the registry publishes at /.well-known/registry-jwks.json (the route itself, on a REAL PostgreSQL), while a changed byte does not; a
registry with no card key yet sends nothing (it never mints a key to ping). The cycle: the first epoch a process sees is its baseline (the
index's own crawl covers a boot); a changed epoch is posted to EVERY configured index once; one ping a minute per index, a change inside the
minute waits and the newest epoch goes when the minute is up; an index that fails is named and the others are still told, and the failed
epoch is not re-sent (the index's cadence re-reads it); off sends nothing at all.

RED before: no services/directory_ping. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (the cycle's tests do not read it).
"""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from agentvault_registry.services import directory_ping as dp

URL = os.environ.get("ORGS_TEST_DB")
SPIFFE = "spiffe://sandbox-b.test/registry/sandbox-beta"
IDX_A, IDX_B = "https://index-a.example.org:8443", "https://index-b.example.org:8443"


# ── the switch ───────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value,on", [(None, False), ("", False), ("false", False), ("off", False), ("maybe", False),
                                      ("true", True), ("1", True), ("yes", True), ("ON", True)])
def test_off_by_default_and_only_a_yes_word_turns_it_on(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv("DIRECTORY_CARD_PING_ENABLED", raising=False)
    else:
        monkeypatch.setenv("DIRECTORY_CARD_PING_ENABLED", value)
    assert dp.enabled() is on


# ── the signature, on a real store and the real key set ────────────────────────────────────────────────────────────

needs_db = pytest.mark.skipif(not URL, reason="needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.")


@pytest.fixture
async def store():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from agentvault_registry import models
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _published_keys(db):
    from agentvault_registry.routers.registry_card import get_well_known_registry_jwks
    return json.loads((await get_well_known_registry_jwks(db=db)).body)["keys"]


@needs_db
async def test_the_ping_is_signed_with_the_card_key_and_verifies_against_the_published_key_set(store):
    from agentvault_registry.services.registry_card_keystore import get_or_mint_signing_key
    from agentvault_registry.services.registry_card_signer_impl import verify_with_jwk
    async with store() as db:
        row = await get_or_mint_signing_key(db, SPIFFE)                   # the key the card is signed with
        env = await dp.signed_ping(db, registry_name="Sandbox Beta", spiffe_id=SPIFFE, card_etag="sha256:e2")
        keys = await _published_keys(db)
    assert set(env) == {"ping", "signature"}
    assert set(env["ping"]) == {"kind", "registry_name", "card_etag", "signed_at"} and env["ping"]["kind"] == dp.KIND
    assert (env["ping"]["registry_name"], env["ping"]["card_etag"]) == ("Sandbox Beta", "sha256:e2")
    sig = env["signature"]
    assert sig["alg"] == "EdDSA" and sig["kid"] == f"{SPIFFE}#{row.rotation_seq}"
    key = next(k for k in keys if k["kid"] == sig["kid"])
    assert verify_with_jwk(env["ping"], sig["value"], key) is True
    assert verify_with_jwk(dict(env["ping"], card_etag="sha256:e3"), sig["value"], key) is False     # a changed byte does not verify


@needs_db
async def test_a_registry_with_no_card_key_sends_nothing_and_mints_nothing(store):
    from sqlalchemy import func, select
    from agentvault_registry import models
    async with store() as db:
        assert await dp.signed_ping(db, registry_name="Sandbox Beta", spiffe_id=SPIFFE, card_etag="sha256:e2") is None
        assert (await db.execute(select(func.count()).select_from(models.RegistrySigningKey))).scalar_one() == 0


# ── the cycle (the wire and the card's facts replaced; no store read) ───────────────────────────────────────────────


class World:
    def __init__(self, etag="sha256:e1", fail=()):
        self.etag, self.fail, self.posts, self.state = etag, set(fail), [], {}

    async def facts(self, db):
        return {"registry_name": "Sandbox Beta", "spiffe_id": SPIFFE, "card_etag": self.etag}

    async def sign(self, db, *, registry_name, spiffe_id, card_etag):
        return {"ping": {"kind": dp.KIND, "registry_name": registry_name, "card_etag": card_etag, "signed_at": "t"},
                "signature": {"alg": "EdDSA", "kid": f"{spiffe_id}#1", "value": "v"}}

    async def post(self, url, envelope):
        self.posts.append((url, envelope["ping"]["card_etag"]))
        if url in self.fail:
            return None, "unreachable"
        return 202, {"scheduled": True}

    def cycle(self, now, urls=(IDX_A, IDX_B)):
        return asyncio.run(dp.run_cycle(None, state=self.state, now=now, urls=list(urls), facts=self.facts, sign=self.sign, post=self.post))


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("DIRECTORY_CARD_PING_ENABLED", "true")


def test_the_first_epoch_is_the_baseline_and_a_change_is_posted_to_every_index_once(on):
    w = World()
    out = w.cycle(1000)
    assert w.posts == [] and out["baseline"] is True                    # a boot is covered by the index's own crawl
    w.etag = "sha256:e2"
    out = w.cycle(1030)
    assert w.posts == [(IDX_A, "sha256:e2"), (IDX_B, "sha256:e2")]
    assert out["sent"] == ["index-a.example.org", "index-b.example.org"]
    w.cycle(1100)
    assert len(w.posts) == 2                                             # the same epoch is not sent twice


def test_one_ping_a_minute_per_index_the_newest_epoch_goes_when_the_minute_is_up(on):
    w = World()
    w.cycle(1000)
    w.etag = "sha256:e2"
    w.cycle(1030)
    w.etag = "sha256:e3"
    out = w.cycle(1060)                                                  # 30 s after the last ping: held
    assert out["held"] == ["index-a.example.org", "index-b.example.org"] and len(w.posts) == 2
    w.etag = "sha256:e4"
    w.cycle(1091)                                                        # 61 s after: the newest epoch goes
    assert w.posts[2:] == [(IDX_A, "sha256:e4"), (IDX_B, "sha256:e4")]


def test_a_failed_index_is_named_the_others_are_told_and_the_epoch_is_not_resent(on):
    w = World(fail={IDX_A})
    w.cycle(1000)
    w.etag = "sha256:e2"
    out = w.cycle(1030)
    assert out["failed"] == [{"index": "index-a.example.org", "status": None, "detail": "unreachable"}]
    assert out["sent"] == ["index-b.example.org"]
    w.cycle(1200)
    assert len(w.posts) == 2                                             # the index's cadence re-reads it; no retry loop


def test_a_refusal_is_named_with_the_index_s_own_words(on):
    w = World()

    async def post(url, envelope):
        w.posts.append((url, envelope["ping"]["card_etag"]))
        return 403, "this ping is not signed by Sandbox Beta's card key (signature invalid)"
    w.post = post
    w.cycle(1000)
    w.etag = "sha256:e2"
    out = w.cycle(1030, urls=(IDX_A,))
    assert out["failed"] == [{"index": "index-a.example.org", "status": 403,
                              "detail": "this ping is not signed by Sandbox Beta's card key (signature invalid)"}]


def test_a_429_means_a_reread_is_already_scheduled(on):
    w = World()

    async def post(url, envelope):
        w.posts.append(url)
        return 429, "a ping a minute per registry; the next re-read is scheduled"
    w.post = post
    w.cycle(1000)
    w.etag = "sha256:e2"
    assert w.cycle(1030, urls=(IDX_A,))["sent"] == ["index-a.example.org"]


def test_no_card_key_no_ping_and_the_cycle_says_why(on):
    w = World()

    async def sign(db, **kw):
        return None
    w.sign = sign
    w.cycle(1000)
    w.etag = "sha256:e2"
    out = w.cycle(1030)
    assert w.posts == [] and out["no_card_key"] is True


def test_off_sends_nothing_and_reads_nothing(monkeypatch):
    monkeypatch.delenv("DIRECTORY_CARD_PING_ENABLED", raising=False)
    w = World()

    async def facts(db):
        raise AssertionError("off must read nothing")
    w.facts = facts
    assert w.cycle(1000) == {"enabled": False}


def test_no_index_configured_sends_nothing(on, monkeypatch):
    monkeypatch.delenv("DIRECTORY_MTLS_URLS", raising=False)
    monkeypatch.delenv("DIRECTORY_MTLS_URL", raising=False)
    w = World()
    out = asyncio.run(dp.run_cycle(None, state=w.state, now=1000, facts=w.facts, sign=w.sign, post=w.post))
    assert out == {"enabled": True, "indexes": 0} and w.posts == []


# ── the wire ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_ping_goes_to_the_index_s_ping_path_and_the_answer_is_read_back(monkeypatch):
    import httpx
    from agentvault_registry.routers import public_directory
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), json.loads(request.content)))
        if "index-a" in str(request.url):
            return httpx.Response(403, json={"detail": "this ping is not signed by Sandbox Beta's card key (signature invalid)"})
        return httpx.Response(202, json={"scheduled": True, "registry": "Sandbox Beta"})
    monkeypatch.setattr(public_directory, "_client_kwargs", lambda url: {"transport": httpx.MockTransport(handler)})
    env = {"ping": {"kind": dp.KIND}, "signature": {"kid": "k", "value": "v"}}
    assert asyncio.run(dp.post_ping(IDX_A + "/", env)) == (403, "this ping is not signed by Sandbox Beta's card key (signature invalid)")
    assert asyncio.run(dp.post_ping(IDX_B, env)) == (202, {"scheduled": True, "registry": "Sandbox Beta"})
    assert seen[0][:2] == ("POST", IDX_A + "/ping") and seen[0][2] == env and seen[1][1] == IDX_B + "/ping"


def test_an_unreachable_index_is_named_not_raised(monkeypatch):
    import httpx
    from agentvault_registry.routers import public_directory

    def handler(request):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(public_directory, "_client_kwargs", lambda url: {"transport": httpx.MockTransport(handler)})
    assert asyncio.run(dp.post_ping(IDX_A, {"ping": {}, "signature": {}})) == (None, "unreachable: ConnectError")


# ── the worker and its launch ────────────────────────────────────────────────────────────────────────────────────────


def test_the_worker_checks_as_leader_and_takes_a_fresh_baseline_after_losing_leadership(monkeypatch):
    import contextlib
    from agentvault_registry import database
    from agentvault_registry.background_tasks import directory_card_ping_worker as worker, leader, vitals
    turns, states = iter([True, True, False, True]), []

    async def lead(worker_id):
        assert worker_id == worker.WORKER_ID
        return next(turns)

    async def run_cycle(db, *, state, now):
        states.append(dict(state))
        state["_baseline"] = "e1"
        return {"sent": [], "held": [], "failed": []}

    class Ctx:
        def note(self, **kw):
            pass

    @contextlib.asynccontextmanager
    async def cycle(worker_id):
        yield Ctx()

    @contextlib.asynccontextmanager
    async def session():
        yield None

    async def register(*a, **kw):
        return None
    slept = []

    async def sleep(s):
        slept.append(s)
        if len(slept) == 4:
            worker.stop_directory_card_ping_worker()
    monkeypatch.setattr(leader, "try_acquire_leadership", lead)
    monkeypatch.setattr(vitals, "cycle", cycle)
    monkeypatch.setattr(vitals, "register", register)
    monkeypatch.setattr(database, "AsyncSessionLocal", session)
    monkeypatch.setattr(dp, "run_cycle", run_cycle)
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    asyncio.run(worker.directory_card_ping_loop())
    assert states == [{}, {"_baseline": "e1"}, {}]                       # the third turn was not the leader: its state was dropped
    assert slept == [30, 30, 30, 30]


def test_main_starts_the_worker_only_with_the_switch_on():
    import ast
    import pathlib
    from agentvault_registry import main as _main_module  # noqa: F401  (the module the app boots)
    src = (pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "main.py").read_text()
    tree = ast.parse(src)
    starts = [n for n in ast.walk(tree) if isinstance(n, ast.If) and "_card_ping_enabled" in ast.unparse(n.test)]
    assert len(starts) == 1
    assert "asyncio.create_task(directory_card_ping_loop())" in ast.unparse(starts[0])
    assert src.count("directory_card_ping_loop()") == 1                  # started nowhere else
