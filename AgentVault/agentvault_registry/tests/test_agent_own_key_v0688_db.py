"""V0688 87-HK: the key an agent made itself, on a REAL Postgres and through the routes (services/agent_own_key, migrations 0326 and
0327). What an agent hands over and signs in with is in test_agent_key_sign_in_v0688_db.py, in this file's world.

- an enrollment with a certificate request writes the key down: its algorithm, its id and public half, the first and the latest
  certificate and until when that one holds. A renewal with the same key keeps the first; another key takes its place; an
  enrollment without a request ends it; a certificate that was not issued changes nothing;
- it is shown to the agent (mtls-status) and to its owner (GET /api/v1/agents/{did}/own-key), to nobody else, and not while the
  agent is not enrolled;
- one key is in force per agent, whatever two enrollments do at the same time; the twenty latest ended ones are kept;
- 87-KS: an enrollment is written and told once, when something about it is new: not at a renewal, and each time an agent comes back;
- an operator of this frame has a request signed for its own agents only: not for this registry's, in no spelling of the DID, not
  for one whose card came from another registry, and not for one whose DID names another frame;
- migrations 0326 and 0327 build what the models declare, and go back.

Everything runs but SPIRE: the frame runner's socket is answered by tests/_own_key.Runner, which signs real certificates.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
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
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry.core import mtls_auth  # noqa: E402
from agentvault_registry.services import agent_certificate, agent_own_key  # noqa: E402
from agentvault_registry.services import agent_spire as ih  # noqa: E402
from agentvault_registry.services import spire_ops_client as soc  # noqa: E402
from tests import _audit_log_table  # noqa: E402
from tests._own_key import KEY, NODE, Runner, made, pem, uri  # noqa: E402

ENROLL, STATUS, LEAVE = "/api/v1/agent/enable-mtls", "/api/v1/agent/mtls-status", "/api/v1/agent/disable-mtls"
OWNERS = "/api/v1/agents/{}/own-key"
SIGN = "/api/v1/federation/ironhand/sign-agent-proxy"
TD = ih.TRUST_DOMAIN
LISBON, PORTO = (f"spiffe://{TD}/operator/{name}/registry" for name in ("lisbon", "porto"))
OTHER = ec.generate_private_key(ec.SECP256R1())
MARKER = "m" * 20 + "a1b2c3d4e5f6" + "z" * 20
UTC = dt.timezone.utc
HERE = "https://registry.example.org"
PASSWORD = "the owner's password"
SECRETS = ("the first agent's secret", "the second agent's secret")


@pytest.fixture(scope="module")
def hashed():
    """Hashing is slow on purpose, so it is done once for the file."""
    from agentvault_registry import security
    return SimpleNamespace(password=security.hash_password(PASSWORD), secrets=[security.hash_password(s) for s in SECRETS])


@pytest.fixture
async def w(monkeypatch, hashed):
    from agentvault_registry import database, models, security
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.core.federation_auth import require_peer_registry_identity
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import admin_agents, agent_bundle, agent_key, agent_mtls, auth_secure, onboarding
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=8)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(conn)
    for name in ("AGENT_RBAC_MODE", "IRONHAND_INLINE_SVID_TTL_SECONDS", "OPA_ENABLED", "PUBLIC_UI_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PUBLIC_URL", HERE)
    monkeypatch.setenv("IRONHAND_INLINE_SVID_ENABLED", "true")
    monkeypatch.setenv(ih.IRONHAND_MODE_ENV, "runner")
    monkeypatch.setenv("OPERATOR_SPIRE_AGENT_FINGERPRINT", NODE)
    monkeypatch.setenv("REGISTRY_PROXY_TRUST_SECRET", MARKER)
    runner, emitter = Runner(), StrictEmitter()

    async def quiet(*a, **k):
        return 0

    async def notify(kind, to, **k):
        w.notices.append((kind, list(to), k))
        return 1
    monkeypatch.setattr(push_notify, "notify", notify)
    monkeypatch.setattr(shared_limiter, "enabled", False)
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)
    monkeypatch.setattr(soc, "call", runner.call)
    monkeypatch.setattr(ih, "_get_docker_client", lambda: pytest.fail("the docker path was taken"))
    monkeypatch.setattr(agent_mtls, "local_container_exists_for_agent", lambda did: False)
    for module in ("event_emitter", "routers.admin_agents", "routers.onboarding"):
        monkeypatch.setattr(f"agentvault_registry.{module}.get_event_emitter", lambda: emitter)
    monkeypatch.setattr("agentvault_registry.background_tasks.reactor_helpers.dispatch_webhook_for_agents", quiet)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    w = SimpleNamespace(mk=mk, runner=runner, emitter=emitter, peer=LISBON, models=models, notices=[])
    app = w.app = FastAPI()
    register_error_handlers(app)
    app.state.limiter = shared_limiter
    for router in (agent_mtls.router, agent_mtls.owner_router, agent_mtls.admin_router, agent_mtls.federation_router, agent_key.router,
                   agent_key.owner_router, admin_agents.router):
        app.include_router(router)
    for router in (auth_secure.router, onboarding.router, agent_bundle.router):
        app.include_router(router, prefix="/api/v1")

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[require_peer_registry_identity] = lambda: w.peer
    w.outside, w.inside = (httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 1)), base_url="http://registry.test")
                           for ip in ("100.64.0.9", "10.0.0.7"))
    async with mk() as s:
        people = [models.Developer(name=n, email=f"{n}@test.local", hashed_password=hashed.password, is_verified=True,
                                   is_admin=n == "admin") for n in ("owner", "stranger", "admin")]
        s.add_all(people)
        await s.flush()
        agents = [models.Agent(did=f"did:theprotocol:{TD}:{uuid.uuid4()}", client_id=f"c-{i}", hashed_client_secret=hashed.secrets[i],
                               status="active", creator_developer_id=people[0].id, enforcement_status="active") for i in range(2)]
        s.add_all(agents)
        await s.commit()
        w.did, w.second = (a.did for a in agents)
        w.owner_id = people[0].id
        w.person = {p.name: {"Authorization": f"Bearer {security.create_access_token(data={'sub': str(p.id)})}"} for p in people}
        w.person["agent"], w.person["second"] = ({"Authorization": f"Bearer {security.create_access_token(data=security.agent_token_claims(a))}"}
                                                 for a in agents)
    yield w
    await w.outside.aclose()
    await w.inside.aclose()
    await asyncio.sleep(0)
    await engine.dispose()


def csr(did, key=KEY):
    return pem(made((uri(ih._build_spiffe_id(did)),), key))


async def enroll(w, key=KEY, who="agent", client=None, **body):
    did = w.did if who == "agent" else w.second
    r = await (client or w.outside).post(ENROLL, json={**({"csr": csr(did, key)} if key else {}), **body}, headers=w.person[who])
    assert r.status_code == 200, r.text
    return r.json()


async def rows(w, sql="SELECT * FROM agent_own_keys ORDER BY id", commit=False, **p):
    async with w.mk() as s:
        found = [dict(r) for r in (await s.execute(text(sql), p)).mappings().all()]
        if commit:
            await s.commit()
        return found


async def shown(w, who="agent"):
    r = await w.outside.get(STATUS, headers=w.person[who])
    assert r.status_code == 200, r.text
    return r.json()["own_key"]


NAMED, NAMED_OTHER = agent_certificate.describe(KEY.public_key()), agent_certificate.describe(OTHER.public_key())


# ── the record ───────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_enrollment_with_a_request_writes_the_key_down_for_the_agent_and_its_owner(w):
    began = dt.datetime.now(UTC)
    assert await shown(w) is None
    d = await enroll(w)
    assert (d["status"], d["delivery"], d["svid"]["own_key"]) == ("enrolled", "inline", NAMED)
    row, = await rows(w)
    assert (row["agent_did"], row["alg"], row["key_id"], row["public_key"]) == (w.did, *(NAMED[k] for k in ("alg", "key_id", "public_key")))
    assert row["first_certificate_at"] == row["last_certificate_at"] >= began and row["ended_at"] is None and row["ended_by"] is None
    assert row["certificate_until"] == dt.datetime.fromisoformat(d["svid"]["expires_at"])
    own = await shown(w)
    assert {k: own[k] for k in NAMED} == NAMED and set(own) == {*NAMED, "first_certificate_at", "last_certificate_at", "certificate_until",
                                                                "held_at", "signed_in_at", "last_signed_in_at"}
    assert own["held_at"] is own["signed_in_at"] is own["last_signed_in_at"] is None             # nobody handed it over
    assert own["certificate_until"] == row["certificate_until"].strftime("%Y-%m-%dT%H:%M:%SZ")
    r = await w.outside.get(OWNERS.format(w.did), headers=w.person["owner"])
    assert r.status_code == 200 and r.json() == {"agent_did": w.did, "own_key": own, "client_secret_off_at": None}
    async with w.mk() as s:                                                                      # the enrollment itself, as before
        agent = (await s.execute(text("SELECT mtls_enabled, spiffe_id FROM agents WHERE did = :d"), {"d": w.did})).one()
    assert tuple(agent) == (True, ih._build_spiffe_id(w.did)) and w.runner.entries == {ih._build_spiffe_id(w.did)}


async def test_nobody_else_is_told_of_it(w):
    await enroll(w)
    answers = [await w.outside.get(OWNERS.format(did), headers=w.person[who]) for did, who in
               ((w.did, "stranger"), (w.did, "admin"), ("did:theprotocol:nobody", "stranger"), ("did:theprotocol:nobody", "owner"))]
    assert [r.status_code for r in answers] == [404] * 4
    assert len({json.dumps({k: v for k, v in r.json().items() if k != "instance"}) for r in answers}) == 1
    for headers in ({}, w.person["agent"]):
        assert (await w.outside.get(OWNERS.format(w.did), headers=headers)).status_code in (401, 403)
    assert await shown(w, "second") is None
    assert (await w.outside.get(OWNERS.format(w.second), headers=w.person["owner"])).json() == {
        "agent_did": w.second, "own_key": None, "client_secret_off_at": None}


async def test_a_renewal_keeps_the_first_time_and_another_key_takes_its_place(w):
    await enroll(w)
    first, = await rows(w)
    d = await enroll(w)
    assert d["status"] == "already_enrolled"
    renewed, = await rows(w)
    assert renewed["id"] == first["id"] and renewed["first_certificate_at"] == first["first_certificate_at"]
    assert renewed["last_certificate_at"] > first["last_certificate_at"] and renewed["certificate_until"] >= first["certificate_until"]
    assert (await enroll(w, OTHER))["svid"]["own_key"] == NAMED_OTHER
    old, new = await rows(w)
    assert (old["key_id"], old["ended_by"], old["ended_at"]) == (NAMED["key_id"], "agent", new["first_certificate_at"])
    assert (new["key_id"], new["ended_at"]) == (NAMED_OTHER["key_id"], None) and (await shown(w))["key_id"] == NAMED_OTHER["key_id"]
    await enroll(w)                                                                              # and back: the same row, open again
    old, new = await rows(w)
    assert (old["ended_at"], old["ended_by"], old["first_certificate_at"]) == (None, None, first["first_certificate_at"])
    assert new["ended_by"] == "agent" and (await shown(w))["key_id"] == NAMED["key_id"]


@pytest.mark.parametrize("where,delivery", [("outside", "inline"), ("inside", "workload_api")])
async def test_an_enrollment_without_a_request_ends_it(monkeypatch, w, where, delivery):
    from agentvault_registry.routers import agent_mtls
    monkeypatch.setattr(agent_mtls, "mint_agent_svid", lambda did, ttl_seconds: {
        "spiffe_id": "x", "svid_pem": "CERT", "key_pem": "THEIRS", "bundle_pem": "BUNDLE", "ttl_seconds": ttl_seconds, "ttl_capped_by_ca": False,
        "expires_at": None})
    await enroll(w)
    d = await enroll(w, key=None, client=getattr(w, where))
    assert (d["status"], d["delivery"]) == ("already_enrolled", delivery)
    row, = await rows(w)
    assert row["ended_by"] == "agent" and row["ended_at"] > row["last_certificate_at"] and await shown(w) is None
    before = row["ended_at"]
    await enroll(w, key=None, client=getattr(w, where))                                          # there is none to end now
    assert (await rows(w))[0]["ended_at"] == before


async def test_a_certificate_that_was_not_issued_changes_nothing(monkeypatch, w):
    await enroll(w)
    before = await rows(w)
    w.runner.answer = {"rc": 1, "stderr": "SPIRE said no"}
    assert (await enroll(w, OTHER))["delivery"] == "mint_failed"
    r = await w.outside.post(ENROLL, json={"csr": csr(w.second)}, headers=w.person["agent"])
    assert r.status_code == 400 and r.json()["error"]["context"] == {"expected_spiffe_id": ih._build_spiffe_id(w.did)}
    monkeypatch.setenv("IRONHAND_INLINE_SVID_ENABLED", "false")
    for key in (OTHER, None):
        assert (await enroll(w, key))["delivery"] == "unavailable"
    assert await rows(w) == before


async def test_a_first_enrollment_that_fails_leaves_the_agent_as_it_was(w):
    w.runner.answer = {"rc": 1, "stderr": "SPIRE said no"}
    assert (await enroll(w))["status"] == "not_enrolled"
    async with w.mk() as s:
        assert tuple((await s.execute(text("SELECT mtls_enabled, spiffe_id FROM agents WHERE did = :d"), {"d": w.did})).one()) == (False, None)
    assert await rows(w) == [] and w.runner.entries == set()


async def test_it_is_not_shown_while_the_agent_is_not_enrolled(w):
    await enroll(w)
    first, = await rows(w)
    r = await w.outside.post(LEAVE, headers=w.person["agent"])
    assert r.status_code == 200 and r.json()["status"] == "unenrolled"
    assert await shown(w) is None and await rows(w) == [first]
    assert (await w.outside.get(OWNERS.format(w.did), headers=w.person["owner"])).json()["own_key"] is None
    assert (await enroll(w))["status"] == "enrolled"
    assert (await shown(w))["first_certificate_at"] == first["first_certificate_at"].strftime("%Y-%m-%dT%H:%M:%SZ")
    r = await w.outside.post(f"/api/v1/admin/ironhand/revoke/{w.did}", headers=w.person["admin"])
    assert r.status_code == 200, r.text
    assert await shown(w) is None
    r = await w.outside.post(ENROLL, json={"csr": csr(w.did)}, headers=w.person["agent"])
    assert r.status_code == 403 and "administrator" in r.json()["detail"]


async def test_two_agents_may_hold_one_key(w):
    """A box with one chip may run two agents with the key in it: each has its own name and its own certificate."""
    await enroll(w)
    await enroll(w, who="second")
    assert {r["agent_did"]: r["ended_at"] for r in await rows(w)} == {w.did: None, w.second: None}


async def test_one_key_is_in_force_whatever_two_enrollments_do_at_once(w):
    keys = [agent_certificate.describe(ec.generate_private_key(ec.SECP256R1()).public_key()) for _ in range(6)]
    until = (dt.datetime.now(UTC) + dt.timedelta(minutes=10)).isoformat()

    async def one(key):
        async with w.mk() as s:
            await agent_own_key.note(s, w.did, {"own_key": key, "expires_at": until})
            await asyncio.sleep(0.05)                                                            # the others are on their way meanwhile
            await s.commit()
    for _ in range(3):
        await asyncio.gather(*(one(k) for k in keys))
        got = await rows(w)
        assert len(got) == 6 and sum(r["ended_at"] is None for r in got) == 1


async def test_the_twenty_latest_ended_keys_are_kept(w):
    now = dt.datetime.now(UTC)
    keys = [agent_certificate.describe(ec.generate_private_key(ec.SECP256R1()).public_key()) for _ in range(agent_own_key.KEPT + 4)]
    async with w.mk() as s:
        for key in keys[:2]:                                                                     # another agent's, one of them ended
            await agent_own_key.note(s, w.second, {"own_key": key, "expires_at": now.isoformat()}, now)
        for i, key in enumerate(keys):
            await agent_own_key.note(s, w.did, {"own_key": key, "expires_at": now.isoformat()}, now + dt.timedelta(seconds=i))
        await s.commit()
    got = [r["key_id"] for r in await rows(w, "SELECT key_id FROM agent_own_keys WHERE agent_did = :d ORDER BY id", d=w.did)]
    assert got == [k["key_id"] for k in keys[3:]] and len(got) == agent_own_key.KEPT + 1
    assert len(await rows(w, "SELECT 1 FROM agent_own_keys WHERE agent_did = :d", d=w.second)) == 2


# ── who hears of an enrollment ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def told(monkeypatch, w):
    """What the event store and the webhooks were told, and the two rows an enrollment writes as they stand."""
    from agentvault_registry.background_tasks import reactor_helpers
    from agentvault_registry.routers import agent_mtls
    hooks = []

    def dispatch(kind, data, to, source_label):
        hooks.append((kind, data, to, source_label))
        return asyncio.sleep(0)
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", dispatch)

    async def stands():
        return (await rows(w, "SELECT a.xmin::text AS agent, c.xmin::text AS card, a.mtls_enabled AS on, a.spiffe_id, a.mtls_enrolled_at AS since, "
                              "c.card_data->'federation_metadata' AS said FROM agents a LEFT JOIN agent_cards c ON c.agent_did = a.did WHERE a.did = :d",
                           d=w.did))[0]

    def entries(readable):
        real = ih.check_agent_spire_entry
        monkeypatch.setattr(agent_mtls, "check_agent_spire_entry", real if readable else lambda did: None)
    return SimpleNamespace(hooks=hooks, events=w.emitter.received, stands=stands, entries=entries)


@pytest.mark.parametrize("key", [KEY, None], ids=["its own key", "a key pair"])
@pytest.mark.parametrize("mode", ["proxy", "runner"])
async def test_a_renewal_is_neither_written_nor_told(w, told, monkeypatch, caplog, key, mode):
    """An operator's registry cannot read its frame's SPIRE, and an entry can be gone: the whole way is taken again then."""
    from agentvault_registry.routers import agent_mtls
    monkeypatch.setattr(agent_mtls, "mint_agent_svid", lambda did, ttl_seconds: {
        "spiffe_id": ih._build_spiffe_id(did), "svid_pem": "CERT", "key_pem": "THEIRS", "bundle_pem": "BUNDLE", "ttl_seconds": ttl_seconds,
        "ttl_capped_by_ca": False, "expires_at": None})
    await card(w, w.did, origin_registry_name="here")
    first = await enroll(w, key=key)
    assert (first["status"], first["delivery"]) == ("enrolled", "inline")
    name, it_is = ih._build_spiffe_id(w.did), await told.stands()
    assert it_is["on"] and it_is["said"] == {"origin_registry_name": "here", "spiffe_id": name, "mtls_enabled": True}
    assert told.events == [{"_method": "emit_agent_mtls_enrolled", "agent_did": w.did, "spiffe_id": name, "enrolled_at": it_is["since"]}]
    assert told.hooks == [("agent.mtls_enrolled", {"agent_did": w.did, "spiffe_id": name}, [w.did], "ironhand.enroll")]
    told.entries(False)
    monkeypatch.setattr(agent_mtls, "ironhand_mode", lambda: mode)
    caplog.clear()
    for _ in range(2):
        w.runner.entries.clear()
        d = await enroll(w, key=key)
        assert (d["status"], d["delivery"], d["enrolled_at"]) == ("already_enrolled", "inline", first["enrolled_at"])
        assert w.runner.entries == {name} and await told.stands() == it_is                       # the entry is there again, and nothing else is written
    assert len(told.events) == len(told.hooks) == 1
    assert ("SPIRE entry missing" in caplog.text) == (mode == "runner")                          # where it can be read, it is worth a line


async def test_a_renewal_puts_the_card_right_and_tells_nobody(w, told):
    await card(w, w.did)
    await enroll(w)
    it_was = await told.stands()
    await rows(w, "UPDATE agent_cards SET card_data = '{\"name\": \"an agent\", \"federation_metadata\": null}' RETURNING 1", commit=True)
    told.entries(False)
    assert (await enroll(w))["status"] == "already_enrolled"
    it_is = await told.stands()
    assert it_is["said"] == it_was["said"] == {"spiffe_id": ih._build_spiffe_id(w.did), "mtls_enabled": True}
    assert it_is["agent"] == it_was["agent"] and len(told.events) == len(told.hooks) == 1


async def test_an_agent_that_comes_back_is_told_again_and_so_is_its_leaving(w, told):
    for _ in range(2):
        assert (await enroll(w))["status"] == "enrolled"
        assert (await w.outside.post(LEAVE, headers=w.person["agent"])).status_code == 200
    assert (await enroll(w))["status"] == "enrolled"
    assert (await w.outside.post(f"/api/v1/admin/ironhand/revoke/{w.did}", headers=w.person["admin"])).json()["status"] == "revoked"
    assert [e["_method"].rsplit("_", 1)[1] for e in told.events] == ["enrolled", "revoked"] * 3
    since = [e["enrolled_at"] for e in told.events]
    assert since[0::2] == since[1::2] and len(set(since)) == 3                                   # an end names the enrollment it ends
    assert [h[0].rsplit("_", 1)[1] for h in told.hooks] == ["enrolled", "revoked"] * 3


@pytest.mark.parametrize("before", ["mtls_enabled = true, spiffe_id = 'spiffe://an.earlier.example.org/agent/x'", "mtls_enabled = false, spiffe_id = :n"],
                         ids=["under another name", "after a suspension, which keeps the name"])
async def test_what_is_new_is_told(w, told, before):
    name, long_ago = ih._build_spiffe_id(w.did), dt.datetime(2026, 1, 1, tzinfo=UTC)
    await rows(w, f"UPDATE agents SET {before}, mtls_enrolled_at = :t WHERE did = :d AND :n <> '' RETURNING 1", commit=True, d=w.did, n=name, t=long_ago)
    told.entries(False)
    assert (await enroll(w))["status"] == "enrolled"
    it_is = await told.stands()
    assert (it_is["on"], it_is["spiffe_id"]) == (True, name) and it_is["since"] > long_ago
    assert [e["enrolled_at"] for e in told.events] == [it_is["since"]] and len(told.hooks) == 1


async def test_an_administrators_enrollment_is_told_when_it_is_one(w, told):
    async def by_the_administrator():
        r = await w.outside.post(f"/api/v1/admin/ironhand/enroll/{w.did}", headers=w.person["admin"])
        assert r.status_code == 200 and r.json() == {"status": "enrolled", "did": w.did, "spiffe_id": ih._build_spiffe_id(w.did)}
        return await told.stands()
    await card(w, w.did)
    it_is = await by_the_administrator()
    assert it_is["on"] and told.events[0]["enrolled_at"] == it_is["since"] and told.hooks[0][3] == "ironhand.admin_enroll"
    w.runner.entries.clear()
    assert await by_the_administrator() == it_is and w.runner.entries == {ih._build_spiffe_id(w.did)}
    assert len(told.events) == len(told.hooks) == 1
    await w.outside.post(f"/api/v1/admin/ironhand/revoke/{w.did}", headers=w.person["admin"])
    assert (await by_the_administrator())["on"] and len(told.events) == len(told.hooks) == 3     # his revoke ended, and it is a new one


@pytest.mark.parametrize("what,says", [
    ("UPDATE agents SET mtls_enabled = false, spiffe_id = NULL, mtls_revoked_at = now()", "administrator revoked"),
    ("UPDATE agents SET status = 'suspended'", "must be active"),
])
async def test_what_an_administrator_did_meanwhile_stands(w, told, monkeypatch, what, says):
    """Signing and the entry at SPIRE take a moment: what was decided meanwhile is not written over."""
    real = agent_own_key.certificate_for

    async def a_moment_later(db, did, csr, *, lock=False):
        if lock:
            await rows(w, f"{what} WHERE did = :d RETURNING 1", d=w.did, commit=True)
        return await real(db, did, csr, lock=lock)
    monkeypatch.setattr(agent_own_key, "certificate_for", a_moment_later)
    r = await w.outside.post(ENROLL, json={"csr": csr(w.did)}, headers=w.person["agent"])
    assert r.status_code == 403 and says in r.json()["detail"]
    it_is = await told.stands()
    assert (it_is["on"], it_is["spiffe_id"], it_is["since"]) == (False, None, None) and w.runner.entries == set()
    assert told.events == told.hooks == await rows(w) == []


async def test_an_enrollment_that_was_made_meanwhile_is_not_made_twice(w, told, monkeypatch):
    real, others = agent_own_key.certificate_for, []

    async def a_moment_later(db, did, csr_, *, lock=False):
        if lock and not others:
            others.append(1)
            others.append(await enroll(w))
        return await real(db, did, csr_, lock=lock)
    monkeypatch.setattr(agent_own_key, "certificate_for", a_moment_later)
    d = await enroll(w)
    assert (others[1]["status"], d["status"]) == ("enrolled", "already_enrolled") and d["enrolled_at"] == others[1]["enrolled_at"]
    assert len(told.events) == len(told.hooks) == 1


async def test_nor_when_an_administrator_enrolls_the_agent_at_the_same_time(w, told, monkeypatch):
    real = agent_own_key.identity

    async def a_moment_later(db, did, register):
        await enroll(w)
        return await real(db, did, register)
    monkeypatch.setattr(agent_own_key, "identity", a_moment_later)
    r = await w.outside.post(f"/api/v1/admin/ironhand/enroll/{w.did}", headers=w.person["admin"])
    assert r.status_code == 200 and r.json()["status"] == "enrolled"
    assert [h[3] for h in told.hooks] == ["ironhand.enroll"] and len(told.events) == 1


async def test_a_suspension_and_the_drill_name_the_enrollment_they_end(w, told, monkeypatch):
    from contextlib import asynccontextmanager

    from agentvault_registry.background_tasks import revocation_drill
    from agentvault_registry.services import coordinated_suspension as cs

    async def suspended(act):
        async with w.mk() as s:
            out = await act(s, await s.get(w.models.Agent, (await rows(w, "SELECT id FROM agents WHERE did = :d", d=w.did))[0]["id"]))
            await s.commit()
            return out

    @asynccontextmanager
    async def a_session():
        async with w.mk() as s:
            yield s
    monkeypatch.setattr(revocation_drill, "get_db_context", a_session)
    await enroll(w)
    assert await suspended(lambda s, a: cs._ironhand_revoke(s, a)) == "revoked"
    assert await suspended(cs._ironhand_enroll) == "enrolled"
    assert (await told.stands())["since"] == told.events[-1]["enrolled_at"]
    assert await revocation_drill._revoke_victim(w.did) == ih._build_spiffe_id(w.did)
    assert [e["_method"].rsplit("_", 1)[1] for e in told.events] == ["enrolled", "revoked"] * 2
    first, its_end, second, the_drills = (e["enrolled_at"] for e in told.events)
    assert first == its_end != second == the_drills


async def test_an_administrators_revoke_waits_for_an_enrollment_that_is_being_written(w, told):
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET mtls_enabled = true, spiffe_id = 'spiffe://x', mtls_enrolled_at = now() WHERE did = :d"), {"d": w.did})
        revoke = asyncio.create_task(w.outside.post(f"/api/v1/admin/ironhand/revoke/{w.did}", headers=w.person["admin"]))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if revoke.done() or await rows(w, "SELECT 1 FROM pg_locks WHERE NOT granted"):
                break
        assert not revoke.done()
        await s.commit()
    assert (await asyncio.wait_for(revoke, 20)).json()["status"] == "revoked"
    assert (await told.stands())["on"] is False and told.events[0]["spiffe_id"] == "spiffe://x"


async def test_the_event_store_is_told_of_each_enrollment_and_of_each_end_under_its_own_key(monkeypatch):
    """The store keeps one event per key and passes it on once; a SPIFFE ID stays the same when an agent enrolls again."""
    from agentvault_registry.event_emitter import EventEmitter
    keys, to = [], EventEmitter.__new__(EventEmitter)

    async def emit(event_type, aggregate_id, data, idempotency_key):
        assert set(data) <= {"spiffe_id", "agent_did", "reason", "revoked_by"}                   # what they say is what it was
        keys.append(idempotency_key)
        return True
    monkeypatch.setattr(to, "emit", emit)
    did = f"did:theprotocol:{'a' * 40}.sandbox.example.org:{uuid.uuid4()}"
    name, then, later = ih._build_spiffe_id(did), dt.datetime(2026, 12, 20, 9, 30, 15, 123456, UTC), dt.datetime(2026, 12, 20, 9, 31, tzinfo=UTC)
    for at in (then, then, later):
        await to.emit_agent_mtls_enrolled(did, name, enrolled_at=at)
        await to.emit_agent_mtls_revoked(did, name, "agent_unenroll", enrolled_at=at)
    enrolled, revoked = keys[0::2], keys[1::2]
    assert enrolled[0] == enrolled[1] != enrolled[2] and revoked[0] == revoked[1] != revoked[2] and not set(enrolled) & set(revoked)
    assert all(len(k) <= 255 and did in k for k in keys)                                         # the store's column
    await to.emit_agent_mtls_revoked(did, "spiffe://x", enrolled_at=None)                        # a row from before the time was written down
    assert keys[-1] == f"mtls_revoked:{did}:spiffe://x"


# ── whose agent an operator may ask for ──────────────────────────────────────────────────────────────────────────

async def sign(w, did, key=KEY):
    return await w.outside.post(SIGN, json={"agent_did": did, "ttl_seconds": 600, "csr": csr(did, key)}, headers={
        "X-SSL-Client-Cert": "-----BEGIN%20CERTIFICATE-----", "X-SSL-Client-Verify": "SUCCESS", mtls_auth.PROXY_MARKER_HEADER: MARKER})


async def card(w, did, **federation):
    async with w.mk() as s:
        s.add(w.models.AgentCard(developer_id=1, agent_did=did, name="an agent", is_active=True,
                                 card_data={"name": "an agent", **({"federation_metadata": federation} if federation else {})}))
        await s.commit()


async def test_an_operator_is_believed_about_an_agent_this_frame_has_not_heard_of(w):
    for did in (f"did:theprotocol:{TD}:{uuid.uuid4()}", f"did:theprotocol:{uuid.uuid4()}"):
        r = await sign(w, did)
        assert r.status_code == 200 and r.json()["spiffe_id"] == ih._build_spiffe_id(did)
    assert await rows(w) == []                                                                   # the operator keeps its own record


@pytest.mark.parametrize("source", [f"spiffe://{TD}/registry/lisbon", LISBON, f"spiffe://{TD}/service/registry-lisbon"])
async def test_an_operator_asks_for_its_own_agents(w, source):
    for n, field in enumerate(("source_registry", "first_synced_from")):
        did = f"did:theprotocol:{TD}:{uuid.uuid4()}"
        await card(w, did, **{field: source})
        assert (await sign(w, did)).status_code == 200
        w.peer = PORTO
        assert (await sign(w, did)).status_code == 403
        w.peer = LISBON
        assert len(w.runner.asked) == n + 1


async def test_it_asks_for_no_other_registrys_agent(w):
    plain = f"did:theprotocol:{TD}:{uuid.uuid4()}"
    relayed, mine, twice, again = (f"did:theprotocol:{uuid.uuid4()}" for _ in range(4))
    await card(w, plain, source_registry=f"spiffe://{TD}/registry/porto")
    await card(w, relayed, source_registry="spiffe://other.example.org/registry/lisbon")           # the same name in another frame
    await card(w, mine)                                                                          # no source: it was written here
    for did, sources in ((twice, (LISBON, PORTO)), (again, (PORTO, LISBON))):
        for source in sources:
            await card(w, did, source_registry=source)
    for did in (plain, plain.replace(f":{TD}:", f":{TD}-"), relayed, mine, twice, again, f"did:theprotocol:other.example.org:{uuid.uuid4()}"):
        r = await sign(w, did)
        assert r.status_code == 403 and r.json()["detail"].startswith("This agent belongs to another registry"), did
    assert w.runner.asked == []


PROXY_ROUTES = [("register-agent-proxy", "register", {"parent_fingerprint": "b" * 40}), ("mint-agent-proxy", "mint", {}), ("delete-agent-proxy", "delete", {})]
VOUCHED = {"X-SSL-Client-Cert": "-----BEGIN%20CERTIFICATE-----", "X-SSL-Client-Verify": "SUCCESS", mtls_auth.PROXY_MARKER_HEADER: MARKER}
LANES = ("/api/v1/federation/ironhand/", "/api/v1/admin/ironhand/")


@pytest.fixture
def acts(monkeypatch):
    """What a proxy did on the SPIRE server, as (act, did)."""
    from agentvault_registry.routers import agent_mtls
    done = []
    monkeypatch.setattr(agent_mtls, "register_agent_spire_entry", lambda did, **kw: done.append(("register", did)) or f"spiffe://{TD}/agent/x")
    monkeypatch.setattr(agent_mtls, "mint_agent_svid", lambda did, **kw: done.append(("mint", did)) or {"svid_pem": "S"})
    monkeypatch.setattr(agent_mtls, "delete_agent_spire_entry", lambda did, **kw: done.append(("delete", did)) or True)
    return done


async def proxy(w, lane, path, did, **extra):
    return await w.outside.post(lane + path, json={"agent_did": did, **extra}, headers=VOUCHED)


@pytest.mark.parametrize("lane", LANES)
@pytest.mark.parametrize("path,act,extra", PROXY_ROUTES)
async def test_an_operator_has_the_proxies_act_for_its_own_agents_and_a_sibling_has_them_refused(w, acts, lane, path, act, extra):
    did = f"did:theprotocol:{TD}:{uuid.uuid4()}"
    await card(w, did, source_registry=LISBON)
    w.peer = PORTO
    r = await proxy(w, lane, path, did, **extra)
    assert r.status_code == 403 and r.json()["detail"].startswith("This agent belongs to another registry"), r.text
    assert acts == []
    w.peer = LISBON
    r = await proxy(w, lane, path, did, **extra)
    assert r.status_code == 200, r.text
    assert acts == [(act, did)]


@pytest.mark.parametrize("lane", LANES)
@pytest.mark.parametrize("path,act,extra", PROXY_ROUTES)
async def test_a_proxy_refuses_an_agent_another_registry_gave_a_card_for_and_a_did_that_names_another_frame(w, acts, lane, path, act, extra):
    relayed, other_frame, mine = (f"did:theprotocol:{TD}:{uuid.uuid4()}", f"did:theprotocol:other.example.org:{uuid.uuid4()}", f"did:theprotocol:{uuid.uuid4()}")
    await card(w, relayed, source_registry="spiffe://other.example.org/registry/lisbon")            # the same name in another frame
    await card(w, mine)                                                                          # no source: it was written here
    for did in (relayed, other_frame, mine):
        r = await proxy(w, lane, path, did, **extra)
        assert r.status_code == 403 and r.json()["detail"].startswith("This agent belongs to another registry"), (did, r.text)
    assert acts == []


@pytest.mark.parametrize("lane", LANES)
@pytest.mark.parametrize("path,act,extra", PROXY_ROUTES)
async def test_a_registry_of_another_trust_domain_has_no_proxy_served(w, acts, lane, path, act, extra):
    did = f"did:theprotocol:{TD}:{uuid.uuid4()}"
    await card(w, did, source_registry=LISBON)
    for who in ("spiffe://other.example.org/service/registry", "spiffe://other.example.org/operator/lisbon/registry"):
        w.peer = who
        r = await proxy(w, lane, path, did, trust_domain=TD, **extra)
        assert r.status_code == 403 and "of its own trust domain" in r.json()["detail"], r.text
    w.peer = LISBON
    r = await proxy(w, lane, path, did, trust_domain="other.example.org", **extra)
    assert r.status_code == 403 and "not the caller's own" in r.json()["detail"], r.text
    assert acts == []


async def test_this_registrys_own_agents_are_out_of_reach_in_every_spelling(w):
    """A certificate's name holds the DID with hyphens for its colons, so the guard asks by the name."""
    spelled = w.did.replace(f":{TD}:", f":{TD}-")
    assert spelled != w.did and ih._build_spiffe_id(spelled) == ih._build_spiffe_id(w.did)
    for did in (w.did, spelled):
        r = await sign(w, did)
        assert r.status_code == 403 and "this registry's local agents" in r.json()["detail"], r.text
        for path in ("register-agent-proxy", "mint-agent-proxy", "delete-agent-proxy"):
            r = await w.outside.post(f"/api/v1/admin/ironhand/{path}", json={"agent_did": did, "parent_fingerprint": "b" * 40})
            assert r.status_code == 403, (path, did, r.text)
    assert w.runner.asked == [] and w.runner.entries == set()


# ── the migrations ───────────────────────────────────────────────────────────────────────────────────────────────

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"


def test_the_migrations_build_what_the_models_declare_and_go_back():
    """From a wiped schema, each step in a process of its own (as tests/test_physical_mvp_v0683_db.py does it). `declared` is the
    same tables as the models' create_all makes them: columns with their types, the indexes' and the foreign keys' whole definitions.

    Before 0327 runs, the table holds a key of an agent that is there and one of an agent that is not. Before it is taken back, it
    holds a key with a certificate and one without."""
    code = textwrap.dedent(f"""
        import asyncio, json
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        from alembic.config import Config
        from alembic import command
        async def within(work):
            e = create_async_engine({DB!r})
            async with e.begin() as c:
                out = await work(c)
            await e.dispose()
            return out
        async def wipe(c):
            await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await c.execute(text("CREATE SCHEMA public"))
        async def seen(c):
            tables = "('agent_own_keys', 'agent_sign_in_requests')"
            cols = (await c.execute(text("SELECT table_name, column_name, data_type, character_maximum_length, is_nullable FROM "
                                         f"information_schema.columns WHERE table_schema = 'public' AND (table_name IN {{tables}} OR table_name "
                                         "= 'agents' AND column_name IN ('secret_off_at', 'credential_epoch')) ORDER BY 1, 2"))).all()
            idx = (await c.execute(text(f"SELECT indexdef FROM pg_indexes WHERE tablename IN {{tables}} ORDER BY 1"))).all()
            fks = (await c.execute(text("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'f' AND conrelid IN "
                                        f"(SELECT oid FROM pg_class WHERE relname IN {{tables}}) ORDER BY 1"))).all()
            head = (await c.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            keys = (await c.execute(text("SELECT key_id FROM agent_own_keys ORDER BY 1"))).scalars().all() if cols else []
            return {{"columns": [list(r) for r in cols], "indexes": [r[0] for r in idx], "foreign": [list(r) for r in fks], "head": head,
                    "keys": list(keys)}}
        async def declared(c):
            from agentvault_registry import models
            await c.execute(text("DROP TABLE agent_own_keys, agent_sign_in_requests"))
            await c.execute(text("ALTER TABLE agents DROP COLUMN secret_off_at, DROP COLUMN credential_epoch"))
            from sqlalchemy.schema import CreateColumn
            from sqlalchemy.dialects import postgresql
            for name in ("secret_off_at", "credential_epoch"):
                await c.execute(text("ALTER TABLE agents ADD COLUMN " + str(CreateColumn(models.Agent.__table__.c[name]).compile(
                    dialect=postgresql.dialect()))))
            for model in (models.AgentOwnKey, models.AgentSignInRequest):
                await c.run_sync(model.__table__.create)
            return await seen(c)
        async def put(c, table, **given):
            need = (await c.execute(text("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' AND "
                                         "table_name = :t AND is_nullable = 'NO' AND column_default IS NULL"), {{"t": table}})).all()
            plain = {{"boolean": "false", "integer": "0", "numeric": "0", "timestamp with time zone": "now()"}}
            values = {{**{{name: plain.get(kind, "'x'") for name, kind in need}}, **given}}
            await c.execute(text(f"INSERT INTO {{table}} ({{', '.join(values)}}) VALUES ({{', '.join(values.values())}})"))
        async def two_keys(c):
            await put(c, "developers", id="7")
            await put(c, "agents", did="'did:there'", creator_developer_id="7")
            for did, key in (("did:there", "there"), ("did:gone", "gone")):
                await c.execute(text("INSERT INTO agent_own_keys (agent_did, alg, key_id, public_key, first_certificate_at, "
                                     "last_certificate_at, certificate_until) VALUES (:d, 'ES256', :k, 'p', now(), now(), now())"),
                                {{"d": did, "k": key}})
        async def one_without_a_certificate(c):
            await c.execute(text("UPDATE agent_own_keys SET ended_at = now(), ended_by = 'agent'"))
            await c.execute(text("INSERT INTO agent_own_keys (agent_did, alg, key_id, public_key, held_at) VALUES "
                                 "('did:there', 'ES256', 'handed over', 'p', now())"))
        asyncio.run(within(wipe))
        cfg = Config()
        cfg.set_main_option("script_location", {str(ALEMBIC)!r})
        out = []
        for verb, target, before in (("upgrade", "0326_agent_own_keys", None), ("upgrade", "0327_agent_key_sign_in", two_keys),
                                     ("downgrade", "0326_agent_own_keys", one_without_a_certificate), ("downgrade", "0325_guild_cross_root", None),
                                     ("upgrade", "0327_agent_key_sign_in", None)):
            if before:
                asyncio.run(within(before))
            getattr(command, verb)(cfg, target)
            out.append(asyncio.run(within(seen)))
        out.append(asyncio.run(within(declared)))
        print("RESULT " + json.dumps(out))
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=DB), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    first, up, back, down, again, model = json.loads([x for x in r.stdout.splitlines() if x.startswith("RESULT ")][-1][len("RESULT "):])
    assert down == {"columns": [], "indexes": [], "foreign": [], "head": "0325_guild_cross_root", "keys": []}
    assert first["head"] == "0326_agent_own_keys" and len(first["columns"]) == 10 and len(first["indexes"]) == 3 and first["foreign"] == []
    assert up["keys"] == ["there"] and back == {**first, "keys": ["there"]}
    assert {**up, "keys": []} == again == model and up["head"] == "0327_agent_key_sign_in"
    assert len(up["columns"]) == 13 + 3 + 2 and len(up["indexes"]) == 4 and len(up["foreign"]) == 2
