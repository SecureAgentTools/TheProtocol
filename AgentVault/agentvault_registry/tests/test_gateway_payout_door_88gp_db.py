"""V0688 88-GP: the exchange's gateway pays what it holds for others, through the same doors an agent pays through.

The registry keeps the gateway's row itself. Its ledger token is refused at the one token door unless the caller says why (88-LN), and the
payout lane pays as the gateway through /teg/send. The send doors now say "an act of the registry's" only when the caller's VERIFIED token is
the registry's own act for the very row that pays.

Here the lane, the gateway's own bearer, /teg/send, the transfer doors and the token door are the real code on a real Postgres. Only the
ledger is a double (and, for a receiver on another registry, where that registry is).
"""
import json
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import agent_locations, teg_send  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import exchange_service as svc  # noqa: E402
from agentvault_registry.services import federation_license_gate, spawn_anchor, spiffe_canonical  # noqa: E402
from tests.peer_address_stub import address_is_shown  # noqa: E402

CREDITS_SQL = """
CREATE TABLE exchange_gateway_credits (
    id BIGSERIAL PRIMARY KEY, did VARCHAR(120) NOT NULL, home_registry VARCHAR(128), currency VARCHAR(8) NOT NULL DEFAULT 'BVT',
    amount NUMERIC(36,18) NOT NULL, origin VARCHAR(24) NOT NULL, ref VARCHAR(128) NOT NULL UNIQUE, status VARCHAR(16) NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0, rearm_count INTEGER NOT NULL DEFAULT 0, tx_ref VARCHAR(128),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), paid_at TIMESTAMPTZ)
"""
LOCAL = "did:theprotocol:home.example:trader-1"
AWAY = "did:theprotocol:away.example:trader-2"
TREASURY = "did:theprotocol:orgtreasury-meridian"
RealClient = httpx.AsyncClient


class Ledger:
    """The TEG as these doors ask it: it hands out a token and records each transfer it is told to make."""

    def __init__(self):
        self.tokens_for, self.moves = [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if request.method == "POST" and path.endswith("/auth/token"):
            self.tokens_for.append(body.get("agent_id"))
            return httpx.Response(200, json={"access_token": "teg-token", "expires_in": 900})
        if request.method == "POST" and path.endswith("/token/transfer/outcome"):
            return httpx.Response(404, json={"detail": "Not Found"})        # a ledger that books no ids of the caller's
        if request.method == "POST" and "transfer" in path:
            self.moves.append((path, body.get("receiver_agent_id") or body.get("target_agent_id"), Decimal(str(body.get("amount")))))
            tid = str(uuid.uuid4())
            return httpx.Response(200, json={"transaction_id": tid, "transfer_id": tid, "status": "completed", "sender_agent_id": "x",
                                             "receiver_agent_id": "y", "amount": str(body.get("amount")), "fee_amount": "0",
                                             "new_sender_balance": "100", "timestamp": "2026-12-26T00:00:00+00:00"})
        return httpx.Response(200, json={})


class Wire(httpx.AsyncBaseTransport):
    """This registry's own address is served by the app itself; every other address is the ledger."""

    def __init__(self, app, ledger):
        self.app, self.ledger = httpx.ASGITransport(app=app), ledger

    async def handle_async_request(self, request):
        if request.url.host == "localhost":
            return await self.app.handle_async_request(request)
        await request.aread()
        return self.ledger(request)


def agent_row(did, developer_id):
    return models.Agent(did=did, client_id=f"c-{uuid.uuid4()}", hashed_client_secret="x" * 40, creator_developer_id=developer_id,
                        status="active")


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("DROP TABLE exchange_gateway_credits"))
        await conn.execute(text(CREDITS_SQL))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)      # the list of the sends that are out is written through it (90-HS)
    async with maker() as db:
        developer = models.Developer(email="market@example.org", hashed_password="x" * 40, name="market")
        db.add(developer)
        await db.flush()
        rows = {did: agent_row(did, developer.id) for did in (svc.GATEWAY_DID, LOCAL, TREASURY)}
        db.add_all(rows.values())
        await db.commit()

    async def _db():
        async with maker() as session:
            yield session

    app = FastAPI()
    app.include_router(ti.router, prefix="/api/v1")
    app.include_router(teg_send.router)
    app.dependency_overrides[get_db] = _db
    app.state.limiter = ti.limiter
    ledger = Ledger()
    wire = Wire(app, ledger)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: RealClient(transport=wire, timeout=30.0))
    teg_client = RealClient(transport=wire, timeout=30.0)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: teg_client)
    monkeypatch.setattr(teg_send, "_send_client", None)
    monkeypatch.setattr(svc, "_GATEWAY_ROLE_OK", True)
    monkeypatch.setattr(ti.limiter, "enabled", False)

    # where the other registry is (federation, not the ledger)
    async def _where(db, did):
        return ("teg-layer-away", "registry-away")

    async def _same_unit(db, target_peer=None):
        return ti._local_frame_currency()

    async def _domain(db, **k):
        return "away.example"

    async def _nothing(*a, **k):
        return None

    async def _in_federation(*a, **k):
        return [{"name": "away", "url": "http://away-registry:8000"}]

    async def _no_partner():
        return False

    async def _url(registry_id, **kw):
        return "http://away-teg:8080"

    monkeypatch.setattr(ti, "_resolve_receiver_registry", _where)
    monkeypatch.setattr(ti, "_resolve_peer_currency", _same_unit)
    monkeypatch.setattr(ti, "_resolve_target_teg_url", _url)
    address_is_shown(monkeypatch, ti)
    monkeypatch.setattr(ti, "_partner_rows_held", _no_partner)
    monkeypatch.setattr(federation_license_gate, "assert_registry_not_quarantined", _nothing)
    monkeypatch.setattr(agent_locations, "_compute_trusted_registries", _in_federation)
    monkeypatch.setattr(spiffe_canonical, "resolve_target_trust_domain", _domain)
    ti._teg_token_cache.clear()
    yield SimpleNamespace(maker=maker, app=app, ledger=ledger, rows=rows)
    ti._teg_token_cache.clear()
    await teg_client.aclose()
    await engine.dispose()


async def credit(world_, did, amount, ref):
    async with world_.maker() as db:
        await db.execute(text("INSERT INTO exchange_gateway_credits (did, currency, amount, origin, ref) VALUES (:d, :c, :a, 'unfunded', :r)"),
                         {"d": did, "c": ti._local_frame_currency(), "a": Decimal(amount), "r": ref})
        await db.commit()


async def statuses(world_):
    async with world_.maker() as db:
        return [(r.status, r.tx_ref) for r in (await db.execute(text("SELECT status, tx_ref FROM exchange_gateway_credits ORDER BY id"))).all()]


@pytest.mark.parametrize("trader", [LOCAL, AWAY])
async def test_the_gateway_pays_a_trader_of_the_same_unit(world, trader):
    await credit(world, trader, "2.0895", "r1")
    async with world.maker() as db:
        paid = await svc.repatriate_gateway_credits(db)
    assert paid == 1, await statuses(world)
    assert [s for s, _ in await statuses(world)] == ["paid"]
    assert [(to, amount) for _, to, amount in world.ledger.moves] == [(trader, Decimal("2.0895"))]


async def test_the_bundled_lane_pays_fragments(world):
    await credit(world, LOCAL, "0.3", "f1")
    await credit(world, LOCAL, "0.3", "f2")
    async with world.maker() as db:
        paid = await svc.repatriate_gateway_credits_aggregated(db)
    assert paid == 2, await statuses(world)
    assert [s for s, _ in await statuses(world)] == ["paid", "paid"]
    assert [(to, amount) for _, to, amount in world.ledger.moves] == [(LOCAL, Decimal("0.6"))]


async def send(world_, token, receiver=LOCAL):
    async with RealClient(transport=httpx.ASGITransport(app=world_.app)) as c:
        return await c.post("http://localhost:8000/api/v1/teg/send", json={"receiver_did": receiver, "amount": "1", "message": "m"},
                            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())})


def plain(agent, **extra):
    return security.create_access_token(security.agent_token_claims(agent, **extra))


async def test_control_the_gateways_name_with_any_other_token_stays_refused(world):
    gw = world.rows[svc.GATEWAY_DID]
    for extra in ({}, {"act": {"sub": "service:canary-hub"}}, {"act": {"sub": gw.did}}):
        got = await send(world, plain(gw, **extra))
        assert got.status_code in (401, 403), (extra, got.status_code, got.text[:200])
    assert world.ledger.moves == [] and world.ledger.tokens_for == []


async def test_control_a_treasury_stays_refused_even_with_the_gateways_words(world):
    treasury = world.rows[TREASURY]
    for extra in ({}, {"act": {"sub": "service:exchange-gateway"}}):
        got = await send(world, plain(treasury, **extra))
        assert got.status_code in (401, 403), (extra, got.status_code, got.text[:200])
    assert world.ledger.moves == []


async def test_control_the_gateways_act_opens_no_other_purse(world, monkeypatch):
    """A payment whose money row is another one than the caller's (an anchored purse) is asked at the door as before."""
    treasury = world.rows[TREASURY]

    async def _purse(db, agent, request, record=True):
        return treasury, treasury.did
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    got = await send(world, svc._gateway_bearer(world.rows[svc.GATEWAY_DID], "repatriation"))
    assert got.status_code == 403 and "keeps itself" in got.text, (got.status_code, got.text[:300])
    assert world.ledger.moves == [] and world.ledger.tokens_for == []


def asked(claims, agent_id=7, did=None):
    return security.own_act_of_the_caller(SimpleNamespace(state=SimpleNamespace(agent_claims=claims)),
                                          SimpleNamespace(id=agent_id, did=did or svc.GATEWAY_DID))


def test_own_act_is_the_verified_act_for_the_very_row():
    good = {"id": 7, "did": svc.GATEWAY_DID, "act": {"sub": "service:exchange-gateway"}}
    assert asked(good)
    assert not asked(dict(good, act=None))
    assert not asked(dict(good, act={"sub": "service:canary-hub"}))
    assert not asked(good, agent_id=8)
    assert not asked(good, did=TREASURY)
    assert not asked(dict(good, did=LOCAL), did=LOCAL)
    assert not asked(None)
    assert not security.own_act_of_the_caller(SimpleNamespace(state=SimpleNamespace()), SimpleNamespace(id=7, did=svc.GATEWAY_DID))
