"""V0692 92-CN point 8: a ruling pays the amount that was claimed, at the ledger's scale.

A claim with a part of a unit is paid as it was filed, here and by way of another registry. Through the real ruling, the real slash request, approval and confirmation routes and the real slash
order; the ledger's moves answered as asked, a home of an older release as its own request model answers.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

import httpx
import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

PEER = "https://peer-a.parts.test"
PRESENTER = "spiffe://peer-a.parts.test/service/registry"
COMPLAINANT = "did:theprotocol:peer-a.parts.test:complainant-0000"
CALLBACK = f"{PEER}/api/v1/federation/disputes/slash-confirmation"
FOREIGN = "did:theprotocol:peer-a.parts.test:defendant-0000"
_Real = httpx.AsyncClient


class _Ledger:
    """The ledger's two moves and the origin's callback, answered as asked and written down."""

    def __init__(self):
        self.posted = []
        self.keys = []          # (url, Idempotency-Key) of each ask
        self.answer = None      # a test's own: (url, body) -> (status, payload), or None for a 200

    def client(self, *a, **k):
        outer = self

        class _C:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *x):
                return False

            async def post(self, url, json=None, headers=None, **kw):
                outer.posted.append((url, json))
                outer.keys.append((url, (headers or {}).get("Idempotency-Key")))
                own = outer.answer(url, json) if outer.answer else None
                if own:
                    code, payload = own
                    return SimpleNamespace(status_code=code, text=str(payload), json=lambda: payload)
                return SimpleNamespace(status_code=200, text="ok",
                                       json=lambda: {"transaction_id": "tx-1", "new_source_balance": "0",
                                                     "new_target_balance": str((json or {}).get("amount", "0"))})
        return _C()

    def amounts(self, path_end):
        return [body["amount"] for url, body in self.posted if url.endswith(path_end)]

    def keys_of(self, path_end):
        return [key for url, key in self.keys if url.endswith(path_end)]


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Agent, Base, Developer
    from agentvault_registry.routers import federation_disputes as fd
    from agentvault_registry.services import slash_order
    from tests._doubles import StrictEmitter, no_teg_holds
    monkeypatch.delenv("ZKP_DISPUTE_SLASH_REDUCTION", raising=False)
    engine = create_async_engine(DB, pool_size=6)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    monkeypatch.setattr(fd, "get_event_emitter", lambda: emitter)
    from agentvault_registry.crud import crud_disputes
    monkeypatch.setattr(crud_disputes, "get_event_emitter", lambda: emitter)
    no_teg_holds(monkeypatch)
    from agentvault_registry.services import escrow

    async def no_rows(db, refs):
        return {}
    monkeypatch.setattr(escrow, "rows_under", no_rows)      # the ledger's rows: none, unless a test says so
    ledger = _Ledger()
    monkeypatch.setattr(httpx, "AsyncClient", ledger.client)
    liquid = {}

    async def balances(did):
        return Decimal(liquid.get(did, "100.000000000000000000")), Decimal(0)
    monkeypatch.setattr(slash_order, "read_balances", balances)
    told = []

    async def tell_origin(settlement, confirmation, how, db=None):
        told.append(confirmation)
        return True, "test"
    monkeypatch.setattr(fd, "_tell_origin", tell_origin)
    monkeypatch.setattr(fd.peer_reader, "client", lambda site, *, cls, mode, **kw: ledger.client())

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        admin = Developer(name="admin", email=f"a{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True, is_admin=True)
        s.add_all([owner, admin])
        await s.flush()
        dids = [f"did:theprotocol:home.parts.test:{n}-{uuid.uuid4().hex[:8]}" for n in ("defendant", "complainant")]
        for d in dids:
            s.add(Agent(did=d, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=owner.id, status="active", enforcement_status="active",
                        liquid_balance=Decimal("100")))
        await s.commit()
        ids = SimpleNamespace(owner=owner.id, admin=admin.id, defendant=dids[0], complainant=dids[1])
    yield SimpleNamespace(maker=maker, ledger=ledger, liquid=liquid, told=told, ids=ids, emitter=emitter)
    await engine.dispose()


async def _set_liquid(world, did, amount):
    from agentvault_registry.models import Agent
    async with world.maker() as s:
        agent = (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()
        agent.liquid_balance = Decimal(amount)
        await s.commit()
    world.liquid[did] = amount


def _dispute(world, claimed, *, defendant=None):
    return SimpleNamespace(id=7, amount_claimed=Decimal(claimed), payment_token_id=None, guild_order_id=None,
                           contract_ref=None, defendant_did=defendant or world.ids.defendant,
                           complainant_did=world.ids.complainant, referenced_attestations=None, outcome=None)


async def _rule(world, dispute):
    from agentvault_registry.crud.crud_disputes import process_compensation
    async with world.maker() as s:
        return await process_compensation(s, dispute, "IN_FAVOR_OF_COMPLAINANT")


def _sent(world, method):
    """What reached one of the emitter's own methods."""
    return [r for r in world.emitter.received if r["_method"] == method]


# ─── a ruling here ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("claimed, wire", [("2.75", "2.75"), ("0.5", "0.5"), ("3", "3"),
                                           ("0.000000000000000001", "0.000000000000000001")])
async def test_a_ruling_here_moves_what_was_claimed(world, claimed, wire):
    out = await _rule(world, _dispute(world, claimed))
    assert out["applied"] is True, out
    assert world.ledger.amounts("/treasury/receive") == [wire]
    assert world.ledger.amounts("/reward-fund") == [wire]
    assert str(out["amount"]) == wire and str(out["amount_requested"]) == wire


async def test_a_defendant_with_less_pays_what_it_has_and_owes_the_rest(world):
    await _set_liquid(world, world.ids.defendant, "1.25")
    out = await _rule(world, _dispute(world, "2.75"))
    assert world.ledger.amounts("/treasury/receive") == ["1.25"]
    assert str(out["amount"]) == "1.25" and str(out["deferred_amount"]) == "1.5" and out["partial"] is True
    owed = world.emitter.assert_received("DisputeCompensationDeferred")["data"]
    assert (str(owed["deferred_amount"]), str(owed["paid_amount"]), str(owed["total_owed"])) == ("1.5", "1.25", "2.75")


# ─── the home of the defendant ────────────────────────────────────────────────────────────────────────────────────

async def _peer(world, *, auto=True):
    from agentvault_registry.models import PeerRegistry
    async with world.maker() as s:
        s.add(PeerRegistry(name="peer-a", base_url=PEER, admin_contact_email="p@parts.test", discovery_auth_info={},
                           status="ACTIVE", peer_type="frame", trust_domain="peer-a.parts.test", spiffe_id=PRESENTER,
                           owner_developer_id=world.ids.owner, auto_slash_enabled=auto,
                           auto_slash_max_avt=Decimal(1000), auto_slash_daily_cap=Decimal(100000)))
        await s.commit()


async def _request(world, amount, **more):
    from agentvault_registry.routers import federation_disputes as fd
    sid = f"set-{uuid.uuid4().hex[:10]}"
    req = fd.SlashRequest(settlement_id=sid, dispute_id=7, ruling="IN_FAVOR_OF_COMPLAINANT", amount=amount,
                          complainant_did=COMPLAINANT, defendant_did=world.ids.defendant, origin_registry_url=PEER,
                          callback_url=CALLBACK, **more)
    async with world.maker() as s:
        out = await fd.receive_slash_request(req, federation_identity=PRESENTER, db=s)
    return sid, out


async def _settlement(world, sid):
    from agentvault_registry.models import CrossRegistrySettlement
    async with world.maker() as s:
        return await s.get(CrossRegistrySettlement, sid)


@pytest.mark.parametrize("asked, confirmed", [("2.75", "2.75"), ("0.5", "0.5"), (3, 3), ("3.0", 3)])
async def test_the_home_slashes_what_is_asked_and_confirms_it(world, asked, confirmed):
    await _peer(world)
    sid, out = await _request(world, asked)
    assert out["status"] == "slashed" and out["slash_type"] == "full", out
    assert [Decimal(a) for a in world.ledger.amounts("/treasury/receive")] == [Decimal(str(asked))]
    body, = [b for u, b in world.ledger.posted if u == CALLBACK]
    # a whole amount crosses back as the integer every release reads, a part of a unit as its digits
    assert body["amount"] == confirmed and type(body["amount"]) is type(confirmed)
    row = await _settlement(world, sid)
    assert row.requested_amount == row.slashed_amount == Decimal(str(asked))


async def test_the_home_takes_the_part_from_what_is_liquid(world):
    await _peer(world)
    await _set_liquid(world, world.ids.defendant, "1.25")
    sid, out = await _request(world, "2.75")
    assert out["slash_type"] == "partial", out
    assert str(out["slashed_amount"]) == "1.25" and str(out["shortfall"]) == "1.5"
    assert (await _settlement(world, sid)).slashed_amount == Decimal("1.25")


async def test_an_administrators_approval_slashes_the_part(world, monkeypatch):
    from agentvault_registry.routers import federation_disputes as fd
    await _peer(world, auto=False)
    sid, out = await _request(world, "2.75")
    assert out["status"] == "pending_admin_approval" and str(out["requested_amount"]) == "2.75", out
    async with world.maker() as s:
        approved = await fd.approve_settlement(sid, body=None, db=s, current_admin=SimpleNamespace(
            id=world.ids.admin, email="admin@parts.test", is_admin=True))
    assert str(approved["slashed_amount"]) == "2.75", approved
    assert world.told[-1]["amount"] == "2.75"
    assert (await _settlement(world, sid)).slashed_amount == Decimal("2.75")


async def test_the_home_refuses_no_amount_at_all(world):
    from agentvault_registry.routers import federation_disputes as fd
    for bad in (0, "-1", "0.0000000000000000001", "1e21", "nan"):
        with pytest.raises(ValueError):
            fd.SlashRequest(settlement_id="s", dispute_id=1, ruling="x", amount=bad, complainant_did=COMPLAINANT,
                            defendant_did=world.ids.defendant, origin_registry_url=PEER, callback_url=CALLBACK)


# ─── the registry that ruled ──────────────────────────────────────────────────────────────────────────────────────

def _home(*, whole_units_only: bool, seen: list):
    """A defendant's home as its release reads the request: the fields' own model and this app's own refusal."""
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from agentvault_registry.errors import validation_exception_handler
    from agentvault_registry.routers import federation_disputes as fd
    from pydantic import BaseModel, Field

    class Before(BaseModel):
        settlement_id: str
        amount: int = Field(..., gt=0)

    model = Before if whole_units_only else fd.SlashRequest
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_exception_handler)

    async def slash(body):
        seen.append(str(body.amount))
        return {"status": "slashed"}
    slash.__annotations__ = {"body": model}        # a local class: a postponed annotation would not resolve
    app.add_api_route("/api/v1/federation/disputes/slash-request", slash, methods=["POST"])
    return app


def _dial(monkeypatch, app):
    """The origin's calls to its peers go to `app`."""
    from agentvault_registry.core import peer_reader
    from agentvault_registry.identity import svid_client
    monkeypatch.setattr(peer_reader, "client",
                        lambda site, *, cls, mode, **kw: _Real(transport=httpx.ASGITransport(app=app)))
    monkeypatch.setattr(svid_client, "get_client_cert_config", lambda: {"verify": False})


async def _sent_row(world):
    from agentvault_registry.models import CrossRegistrySettlement
    async with world.maker() as s:
        return (await s.execute(select(CrossRegistrySettlement))).scalar_one()


@pytest.mark.parametrize("claimed, whole_units_only, asked, status, note", [
    ("2.75", False, ["2.75"], "PENDING_SLASH", None),
    ("3", False, ["3"], "PENDING_SLASH", None),
    ("3", True, ["3"], "PENDING_SLASH", None),
    ("2.75", True, ["2"], "PENDING_SLASH", "2 of the 2.75 claimed were asked of it"),
    ("0.5", True, [], "REFUSED", "0.5 is less than one unit, so nothing was asked of it"),
])
async def test_the_request_to_another_registry(world, monkeypatch, claimed, whole_units_only, asked, status, note):
    from agentvault_registry.crud import crud_disputes
    await _peer(world)
    seen: list = []
    _dial(monkeypatch, _home(whole_units_only=whole_units_only, seen=seen))

    async def reachable(db, did):
        return None
    monkeypatch.setattr(crud_disputes, "why_not_sent", reachable)
    out = await _rule(world, _dispute(world, claimed, defendant=FOREIGN))
    assert seen == asked, out
    row = await _sent_row(world)
    assert row.requested_amount == Decimal(claimed) and row.status == status, (row.status, row.error_message)
    if note:
        assert note in (row.error_message or "") and note in out["reason"], (row.error_message, out["reason"])
    else:
        assert row.error_message is None
    sent, = _sent(world, "emit_dispute_compensation_request")
    assert str(sent["amount"]) == claimed


@pytest.mark.parametrize("whole_units_only, asked", [(False, ["2.75"]), (True, ["2"])])
async def test_the_resend_asks_the_same(world, monkeypatch, whole_units_only, asked):
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.tasks import settlement_reconciliation as sr
    from agentvault_registry.crud import crud_disputes
    await _peer(world)
    seen: list = []
    _dial(monkeypatch, _home(whole_units_only=whole_units_only, seen=seen))

    async def reachable(db, did):
        return None
    monkeypatch.setattr(crud_disputes, "why_not_sent", reachable)
    async with world.maker() as s:
        s.add(CrossRegistrySettlement(
            id="set-again", dispute_id=7, origin_registry_url="https://origin.parts.test", defendant_registry_url="",
            complainant_did=world.ids.complainant, defendant_did=FOREIGN, requested_amount=Decimal("2.75"),
            slashed_amount=0, minted_amount=0, status="PENDING_SLASH", ruling="IN_FAVOR_OF_COMPLAINANT",
            callback_url="https://origin.parts.test/api/v1/federation/disputes/slash-confirmation",
            requested_at=datetime.now(timezone.utc)))
        await s.commit()
    async with world.maker() as s:
        await sr._retry_slash_request(s, await s.get(CrossRegistrySettlement, "set-again"), 0)
    assert seen == asked
    row = await _settlement(world, "set-again")
    assert ("2 of the 2.75 claimed" in row.error_message) is whole_units_only, row.error_message


@pytest.mark.parametrize("confirmed, paid", [("2.75", "2.75"), (2, "2.0")])
async def test_the_confirmation_pays_what_was_slashed(world, monkeypatch, confirmed, paid):
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg
    from agentvault_registry.services import reward_funding
    payouts: list = []

    async def nothing(*a, **k):
        return None

    async def pay(db, **kw):
        payouts.append(kw["amount"])
        return {"status": "completed", "raw": {}, "first_transaction_id": "tx-1", "funded_amount": kw["amount"],
                "shortfall": "0"}
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(fd, "_bind_confirmation_to_caller", lambda *a, **k: None)
    monkeypatch.setattr(fd, "_update_peer_trust_metrics", nothing)
    monkeypatch.setattr(reward_funding, "fund_reward_via_waterfall", pay)
    async with world.maker() as s:
        s.add(CrossRegistrySettlement(
            id="set-paid", dispute_id=7, origin_registry_url="https://origin.parts.test", defendant_registry_url=PEER,
            complainant_did=world.ids.complainant, defendant_did=FOREIGN, requested_amount=Decimal("2.75"),
            slashed_amount=0, minted_amount=0, status="PENDING_SLASH", ruling="IN_FAVOR_OF_COMPLAINANT",
            callback_url="https://origin.parts.test/api/v1/federation/disputes/slash-confirmation",
            requested_at=datetime.now(timezone.utc)))
        await s.commit()
    body = fd.SlashConfirmation(settlement_id="set-paid", status="slashed", amount=confirmed, slash_tx_id="tx-home")
    async with world.maker() as s:
        out = await fd.receive_slash_confirmation(body, federation_identity=PRESENTER, db=s)
    # a whole amount is paid in the words it always was (the payment's key compares the body), a part as it is
    assert payouts == [paid], out
    row = await _settlement(world, "set-paid")
    assert row.status == "SETTLED" and row.slashed_amount == row.minted_amount == Decimal(str(confirmed))
    minted, = _sent(world, "emit_dispute_compensation_minted")
    assert str(minted["amount"]) == str(confirmed)


# ─── the mends of the independent read (orders_v0692/MENDS_92CN_20261231) ─────────────────────────────────────────

def _pays(monkeypatch, *, rows=None):
    """The complainant's payment as it is asked, and the ledger's rows as `rows` has them ({reference: [row]}; an
    exception: they cannot be read)."""
    from agentvault_registry.services import escrow, reward_funding
    payouts: list = []

    async def pay(db, **kw):
        payouts.append((kw["reference_id"], kw["idempotency_key"], kw["reason"], str(kw["amount"])))
        return {"status": "completed", "raw": {}, "first_transaction_id": "tx-1", "funded_amount": str(kw["amount"]),
                "shortfall": "0"}

    async def read(db, refs):
        if isinstance(rows, Exception):
            raise rows
        return {r: (rows or {})[r] for r in refs if r in (rows or {})}
    monkeypatch.setattr(reward_funding, "fund_reward_via_waterfall", pay)
    monkeypatch.setattr(escrow, "rows_under", read)
    return payouts


def _quiet_confirmation(monkeypatch):
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(fd, "_bind_confirmation_to_caller", lambda *a, **k: None)
    monkeypatch.setattr(fd, "_update_peer_trust_metrics", nothing)


async def _waiting(world, sid, *, requested="2.75", age_hours=0):
    """A settlement this registry ruled and asked a home about."""
    from agentvault_registry.models import CrossRegistrySettlement
    async with world.maker() as s:
        s.add(CrossRegistrySettlement(
            id=sid, dispute_id=7, origin_registry_url="https://origin.parts.test", defendant_registry_url=PEER,
            complainant_did=world.ids.complainant, defendant_did=FOREIGN, requested_amount=Decimal(requested),
            slashed_amount=0, minted_amount=0, status="PENDING_SLASH", ruling="IN_FAVOR_OF_COMPLAINANT",
            callback_url="https://origin.parts.test/api/v1/federation/disputes/slash-confirmation",
            requested_at=datetime.now(timezone.utc) - timedelta(hours=age_hours)))
        await s.commit()


async def _confirmed(world, sid, amount):
    from agentvault_registry.routers import federation_disputes as fd
    body = fd.SlashConfirmation(settlement_id=sid, status="slashed", amount=amount, slash_tx_id="tx-home")
    async with world.maker() as s:
        return await fd.receive_slash_confirmation(body, federation_identity=PRESENTER, db=s)


async def _from_the_evidence(world, sid, amount):
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.tasks import settlement_reconciliation as sr
    async with world.maker() as s:
        await sr._compensate_from_slash_evidence(s, await s.get(CrossRegistrySettlement, sid),
                                                 {"amount": amount, "slash_tx_id": "tx-home"})


@pytest.mark.parametrize("amount", ["2.75", 2])
async def test_both_places_pay_the_complainant_under_one_key(world, monkeypatch, amount):
    payouts = _pays(monkeypatch)
    _quiet_confirmation(monkeypatch)
    await _waiting(world, "set-a")
    await _waiting(world, "set-b")
    await _confirmed(world, "set-a", amount)
    await _from_the_evidence(world, "set-b", amount)
    assert len(payouts) == 2 and payouts[0] == payouts[1], (payouts, world.ledger.posted)
    assert payouts[0][:2] == ("dispute-7-comp", "dispute-7-comp")


@pytest.mark.parametrize("ref", ["dispute-7-comp", "ddr-comp-set-a"])
async def test_a_payment_the_ledger_shows_is_not_made_again(world, monkeypatch, ref):
    payouts = _pays(monkeypatch, rows={ref: [{"transaction_id": "tx-before", "amount": "2.75"}]})
    await _waiting(world, "set-a")
    await _from_the_evidence(world, "set-a", "2.75")
    assert payouts == [] and world.ledger.amounts("/reward-fund") == []
    row = await _settlement(world, "set-a")
    assert row.status == "SETTLED" and row.mint_tx_id == "tx-before", (row.status, row.mint_tx_id)


@pytest.mark.parametrize("rows", [{"dispute-7-comp": [{"transaction_id": "tx-part", "amount": "1"}]},
                                  RuntimeError("the rows cannot be read")])
async def test_a_part_paid_or_unreadable_is_not_paid_again(world, monkeypatch, rows):
    payouts = _pays(monkeypatch, rows=rows)
    await _waiting(world, "set-a")
    await _from_the_evidence(world, "set-a", "2.75")
    assert payouts == [] and world.ledger.amounts("/reward-fund") == []
    assert (await _settlement(world, "set-a")).status == "PENDING_SLASH"


async def test_a_slash_found_after_a_day_is_still_paid(world, monkeypatch):
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.tasks import settlement_reconciliation as sr
    payouts = _pays(monkeypatch)

    async def found(settlement):
        return {"amount": "2.75", "slash_tx_id": "tx-home"}
    monkeypatch.setattr(sr, "_check_eventstore_for_slash", found)
    await _waiting(world, "set-a", age_hours=sr.SETTLEMENT_EXPIRY_HOURS + 1)
    async with world.maker() as s:
        await sr._reconcile_single_settlement(s, await s.get(CrossRegistrySettlement, "set-a"))
    row = await _settlement(world, "set-a")
    assert row.status == "SETTLED" and len(payouts) == 1, (row.status, row.error_message)


@pytest.mark.parametrize("says, confirmed", [(True, "1.25"), (False, 1)])
async def test_a_whole_claim_takes_the_part_where_the_origin_reads_it(world, says, confirmed):
    await _peer(world)
    await _set_liquid(world, world.ids.defendant, "1.25")
    await _request(world, 3, **({"takes_parts": True} if says else {}))
    body, = [b for u, b in world.ledger.posted if u == CALLBACK]
    assert body["amount"] == confirmed and type(body["amount"]) is type(confirmed), body


async def test_an_approval_remembers_that_the_origin_reads_parts(world):
    from agentvault_registry.routers import federation_disputes as fd
    await _peer(world, auto=False)
    await _set_liquid(world, world.ids.defendant, "1.25")
    sid, _ = await _request(world, 3, takes_parts=True)
    async with world.maker() as s:
        approved = await fd.approve_settlement(sid, body=None, db=s, current_admin=SimpleNamespace(
            id=world.ids.admin, email="admin@parts.test", is_admin=True))
    assert str(approved["slashed_amount"]) == "1.25", approved


async def test_the_request_says_that_this_registry_reads_parts(world, monkeypatch):
    from fastapi import FastAPI, Request
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.tasks import settlement_reconciliation as sr
    await _peer(world)
    seen: list = []
    app = FastAPI()

    async def slash(request: Request):
        seen.append(await request.json())
        return {"status": "slashed"}
    slash.__annotations__ = {"request": Request}      # a local function: a postponed annotation would not resolve
    app.add_api_route("/api/v1/federation/disputes/slash-request", slash, methods=["POST"])
    _dial(monkeypatch, app)

    async def reachable(db, did):
        return None
    monkeypatch.setattr(crud_disputes, "why_not_sent", reachable)
    await _rule(world, _dispute(world, "3", defendant=FOREIGN))
    row = await _sent_row(world)
    async with world.maker() as s:
        await sr._retry_slash_request(s, await s.get(CrossRegistrySettlement, row.id), 0)
    assert [b.get("takes_parts") for b in seen] == [True, True], seen


# ─── a slash step whose answer is lost ────────────────────────────────────────────────────────────────────────────

def _order(monkeypatch, *sources):
    from agentvault_registry.services import slash_order

    async def order(db):
        return [{"source": s, "max_percent": 100, "enabled": True} for s in sources]
    monkeypatch.setattr(slash_order, "load_order", order)


async def _drain(world, ref, amount):
    from agentvault_registry.models import Agent
    from agentvault_registry.services import slash_order
    async with world.maker() as s:
        agent = (await s.execute(select(Agent).where(Agent.did == world.ids.defendant))).scalar_one()
        out = await slash_order.drain(s, agent, amount, ref=ref, reason="enforcement_slash", reference_id=ref,
                                      actor="test")
        await s.commit()
    return out


def _lost(path_end):
    return lambda url, body: (503, {"detail": "not known"}) if url.endswith(path_end) else None


async def test_an_unknown_move_counts_and_is_asked_again_as_it_was(world, monkeypatch):
    from agentvault_registry.services import slash_steps
    _order(monkeypatch, "liquid", "cascade")      # the owner's other agent comes next
    world.ledger.answer = _lost("/treasury/receive")
    first = await _drain(world, "slash-77", 8)
    assert world.ledger.amounts("/treasury/receive") == ["8", "8"], world.ledger.posted
    assert first.moved == 0
    async with world.maker() as s:
        said = slash_steps.refusal(await slash_steps.made_for(s, "slash-77"))
    assert said and "not known" in said, said
    # the repeat: the move was booked meanwhile (the balance is lower), and the same ask under the same key answers it
    world.ledger.answer = None
    world.liquid[world.ids.defendant] = "3"
    again = await _drain(world, "slash-77", 8)
    assert world.ledger.amounts("/treasury/receive")[2:] == ["8"], world.ledger.posted
    assert len(set(world.ledger.keys_of("/treasury/receive"))) == 1
    assert again.moved == 8 and again.shortfall == 0
    async with world.maker() as s:
        step, = await slash_steps.made_for(s, "slash-77")
    assert step.done is True and step.amount == 8


async def test_an_unknown_move_older_than_the_ledgers_memory_is_not_asked(world, monkeypatch):
    _order(monkeypatch, "liquid", "cascade")
    world.ledger.answer = _lost("/treasury/receive")
    await _drain(world, "slash-78", 8)
    async with world.maker() as s:
        await s.execute(text("UPDATE slash_steps SET at = now() - interval '25 hours'"))
        await s.commit()
    world.ledger.answer = None
    again = await _drain(world, "slash-78", 8)
    assert len(world.ledger.amounts("/treasury/receive")) == 2, world.ledger.posted
    assert again.moved == 0 and "not known" in again.moves[0].note, again.moves


async def test_a_refused_repeat_frees_the_step(world, monkeypatch):
    from agentvault_registry.services import slash_steps
    _order(monkeypatch, "liquid")
    world.ledger.answer = _lost("/treasury/receive")
    await _drain(world, "slash-79", 8)
    world.ledger.answer = lambda url, body: (400, {"detail": "Insufficient balance"})
    again = await _drain(world, "slash-79", 8)
    assert again.moved == 0
    async with world.maker() as s:
        assert await slash_steps.made_for(s, "slash-79") == []


async def test_an_unknown_release_counts_too(world, monkeypatch):
    from agentvault_registry.services import force_unstake, slash_order

    class _Locks:
        async def force_unstake_for_slash(self, **kw):
            return {"slashed": 0, "penalty_moved": 0, "slash_unknown": True,
                    "slash_error": "the slashed units did not move (HTTP 503)"}
    monkeypatch.setattr(force_unstake, "get_force_unstake_service", lambda: _Locks())

    async def balances(did):
        return Decimal(100), Decimal(50)
    monkeypatch.setattr(slash_order, "read_balances", balances)
    _order(monkeypatch, "stake", "liquid")
    out = await _drain(world, "slash-80", 8)
    assert world.ledger.amounts("/treasury/receive") == [] and out.moved == 0, world.ledger.posted


# ─── a ruling here, when the ledger does not confirm ──────────────────────────────────────────────────────────────

def _first(path_end, codes, payload=None):
    left = list(codes)
    return lambda url, body: ((left.pop(0), payload or {"detail": "not known"})
                              if url.endswith(path_end) and left else None)


def _no_advice(words):
    assert "no money moved" not in words and "retry" not in words and "re-drive" not in words, words


@pytest.mark.parametrize("codes, paid", [([503, 503], False), ([503], True), ([409, 409], False)])
async def test_a_ruling_here_asks_the_ledger_once_more(world, codes, paid):
    world.ledger.answer = _first("/treasury/receive", codes)
    out = await _rule(world, _dispute(world, "2.75"))
    assert world.ledger.amounts("/treasury/receive") == ["2.75", "2.75"], out
    assert set(world.ledger.keys_of("/treasury/receive")) == {"ddr-slash-7"}
    assert out["applied"] is paid, out
    if not paid:
        assert world.ledger.amounts("/reward-fund") == [] and "not known" in out["reason"], out
        _no_advice(out["reason"])


async def test_a_refused_slash_says_that_nothing_was_taken(world):
    world.ledger.answer = _first("/treasury/receive", [400, 400], {"detail": "Insufficient balance"})
    out = await _rule(world, _dispute(world, "2.75"))
    assert out["applied"] is False and "nothing was taken" in out["reason"], out
    _no_advice(out["reason"])


@pytest.mark.parametrize("codes, paid", [([503, 503], False), ([503], True)])
async def test_a_payout_is_asked_once_more(world, codes, paid):
    world.ledger.answer = _first("/reward-fund", codes)
    out = await _rule(world, _dispute(world, "2.75"))
    assert world.ledger.amounts("/reward-fund") == ["2.75", "2.75"], out
    assert set(world.ledger.keys_of("/reward-fund")) == {"ddr-comp-7"}
    assert out["applied"] is paid, out
    if not paid:
        assert "not known" in out["reason"], out
        _no_advice(out["reason"])


async def test_a_part_paid_payout_says_how_much(world):
    world.ledger.answer = _first("/reward-fund", [400, 400],
                                 {"status": "exhausted", "funded_amount": "1", "shortfall": "1.75"})
    out = await _rule(world, _dispute(world, "2.75"))
    assert out["applied"] is False and "1 of the 2.75" in out["reason"], out
    _no_advice(out["reason"])


async def test_a_part_payment_reads_what_the_ledger_holds(world):
    world.liquid[world.ids.defendant] = "1.25"       # the registry's copy still says 100
    out = await _rule(world, _dispute(world, "2.75"))
    assert world.ledger.amounts("/treasury/receive") == ["1.25"], out
    assert str(out["deferred_amount"]) == "1.5"


# ─── a payout an owner sends again ────────────────────────────────────────────────────────────────────────────────

class _Rows:
    def __init__(self, row):
        self.row = row

    async def execute(self, *a, **k):
        row = self.row
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row))

    async def commit(self):
        return None


@pytest.mark.parametrize("code, status, asks", [(503, 503, 2), (409, 503, 2), (400, 502, 1)])
async def test_a_redriven_payout_that_is_not_confirmed(monkeypatch, code, status, asks):
    from fastapi import HTTPException
    from agentvault_registry.core import staking_gate
    from agentvault_registry.routers import developers
    from agentvault_registry.services import admin_audit, reward_funding
    from agentvault_registry.teg_client import TEGClientError
    keys: list = []

    async def pay(db, **kw):
        keys.append(kw["idempotency_key"])
        err = TEGClientError(f"HTTP {code}")
        err.teg_status_code = code
        raise err

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(staking_gate, "staking_rewards_enabled", lambda: True)
    monkeypatch.setattr(reward_funding, "fund_reward_via_waterfall", pay)
    monkeypatch.setattr(admin_audit, "log_admin_action", nothing)
    row = {"id": 1, "agent_did": "did:x", "reward_amount": Decimal(5), "distribution_id": "d1", "error_message": "e"}
    with pytest.raises(HTTPException) as caught:
        await developers.redrive_reward(record_id="1", db=_Rows(row), current_developer=SimpleNamespace(id=3))
    said = caught.value.detail
    assert caught.value.status_code == status and keys == ["staking-d1-did:x"] * asks, (said, keys)
    if status == 503:
        assert "not known" in said, said
        _no_advice(said)
