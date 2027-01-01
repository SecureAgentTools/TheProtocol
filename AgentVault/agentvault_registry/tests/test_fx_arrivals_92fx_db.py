"""V0692 92-FX: a payment that arrived through the currency exchange is a row like any other, on a REAL PostgreSQL.

The ledger's rows are in the shape its list answers with; the organization, the peer and the records are real rows of a
database built by the migrations.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.background_tasks import reactor_fx_arrivals  # noqa: E402
from agentvault_registry.routers import organizations as orgs  # noqa: E402
from agentvault_registry.routers import teg_integration as teg  # noqa: E402
from agentvault_registry.services import arrivals, contact_policy, fx_arrivals  # noqa: E402
from agentvault_registry.services.fx_leg_keys import leg_key  # noqa: E402
ROOT = Path(__file__).resolve().parents[1]
ORG = "org-books"
AGENT = "did:theprotocol:test:agent-one"
TREASURY = "did:theprotocol:test:treasury"
PAYER = "did:theprotocol:far.test:client"
RESERVE = "did:theprotocol:teg_system_fx_reserve"
ROUTER = "did:theprotocol:test:fx-router"
GATEWAY = "spiffe://far.test/service/registry"
ROUTE = "11111111-2222-4333-8444-555555555555"
FAR_ROUTE = "99999999-2222-4333-8444-555555555555"


def swap(swap_id, **more):
    return {"swap_id": swap_id, "from": PAYER, "to": TREASURY, "amount_in": "1.000000000000000000", "source_currency": "AVTA",
            "amount_out": "0.497500000000000000", "fee": "0.0025", "dest_currency": "AVT", "rate": "0.5", "source_teg": "teg-layer",
            "dest_teg": "teg-layer", **more}


def row(n, kind, amount, sender, note=None, receiver=TREASURY, arrival=None):
    return {"transaction_id": f"tr-{n}", "transaction_type": kind, "sender_agent_id": sender, "receiver_agent_id": receiver,
            "amount": amount, "fee_amount": "0", "timestamp": f"2027-01-0{n}T10:00:00Z", "attached_message": note, "arrival": arrival}


def credit(n, swap_id, amount="0.497500000000000000"):
    return row(n, "fx_fx_swap_credit", amount, RESERVE, f"fxref:{leg_key(swap_id, 'leg2-credit')}")


class World:
    def __init__(self, sessions, owner):
        self.sessions, self.owner = sessions, owner

    async def books(self):
        async with self.sessions() as db:
            return (await orgs.get_org_statement(org_id=ORG, limit=200, format=None, current_developer=self.owner, db=db))["rows"]


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    built = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DATABASE_URL": URL}, timeout=300)
    assert built.returncode == 0, built.stderr[-2000:]
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    async with sessions() as db:
        owner = models.Developer(name="owner", email="owner@example.org", hashed_password="x", is_verified=True)
        db.add(owner)
        await db.flush()
        db.add(models.Organization(id=ORG, name="Books", slug=ORG, owner_id=owner.id))
        db.add(models.OrganizationMember(id=uuid.uuid4().hex, organization_id=ORG, developer_id=owner.id, role="owner",
                                         is_active=True))
        await db.commit()
    yield World(sessions, owner)
    await engine.dispose()


async def _treasury(w, monkeypatch, listed):
    """The organization's money account and what the ledger answers for it (the ledger itself is not here)."""
    await _agent_here(w)
    async with w.sessions() as db:
        await db.execute(text("UPDATE organizations SET treasury_agent_did = :d WHERE id = :o"), {"d": TREASURY, "o": ORG})
        await db.commit()

    async def answer(agent_id, did, limit=200, purpose=None):
        return listed

    monkeypatch.setattr(contact_policy, "_teg_transactions", answer)


async def _agent_here(w):
    async with w.sessions() as db:
        db.add(models.Agent(did=TREASURY, client_id="books-treasury", hashed_client_secret="x", creator_developer_id=w.owner.id))
        await db.commit()


@pytest.fixture
def router(monkeypatch):
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)


async def _gateway(w):
    async with w.sessions() as db:
        db.add(models.PeerRegistry(name="far-gateway", base_url="https://far.example.org:8443", admin_contact_email="ops@example.org",
                                   status="ACTIVE", discovery_auth_info={}, peer_type="frame", trust_domain="far.test",
                                   owner_developer_id=w.owner.id, spiffe_id=GATEWAY, licence_state="licensed"))
        await db.commit()


async def _file(w, data, sender="far.test"):
    async with w.sessions() as db:
        return await fx_arrivals.file_swap(db, data, sender)


async def _filed(w):
    async with w.sessions() as db:
        return (await db.execute(text("SELECT count(*) FROM fx_arrivals"))).scalar()


async def test_a_copy_names_the_payer_and_the_books_say_what_was_sent(w, monkeypatch, router):
    await _treasury(w, monkeypatch, [credit(2, "swap-a")])
    assert await _file(w, swap("swap-a")) is True
    assert await _file(w, swap("swap-a", amount_out="9")) is False, "a repeated event adds nothing and changes nothing"
    (got,) = await w.books()
    assert (got["source"], got["kind"], got["amount"], got["counterparty"], got["ref"]) == ("ledger", "payment.arrived", "0.4975", PAYER, "tr-2")
    assert (got["via"], got["sent_amount"], got["sent_currency"], got["rate"]) == ("exchange", "1", "AVTA", "0.5")
    assert got["registry"] == "far.test" and got["memo"] is None, "the ledger's own note is no one's words"


async def test_an_order_paid_out_of_escrow_names_who_posted_it(w, monkeypatch, router):
    await _treasury(w, monkeypatch, [credit(2, "swap-e")])
    assert await _file(w, swap("swap-e", **{"from": "did:theprotocol:teg_system_treasury",
                                            "escrow": {"act": "release", "reference": "gwo_x", "payer": PAYER}})) is True
    assert (await w.books())[0]["counterparty"] == PAYER


async def test_a_copy_counts_only_for_an_agent_here_and_from_the_payers_own_network(w, monkeypatch, router):
    await _treasury(w, monkeypatch, [credit(2, "swap-a")])
    assert await _file(w, swap("swap-a"), sender="other.test") is False, "another network speaking for the payer"
    assert await _file(w, swap("swap-a", to="did:theprotocol:test:nobody")) is False
    assert await _file(w, swap("swap-a", to=ROUTER)) is False
    assert await _file(w, swap("swap-a", **{"from": TREASURY})) is False, "an agent of this registry is not named by a copy"
    assert await _filed(w) == 0
    assert await _file(w, swap("swap-a", amount_out="0.4")) is True
    (got,) = await w.books()
    assert (got["counterparty"], got["sent_amount"], got["via"]) == (None, None, "exchange"), "not the amount the ledger holds"


async def test_every_arrival_is_a_row_and_the_rows_add_up(w, monkeypatch, router):
    await _gateway(w)
    listed = [
        credit(1, "swap-unknown", "2.000000000000000000"),
        row(2, "fx_fx_swap_refund", "3.5", RESERVE, f"fxref:{leg_key('swap-mine', 'refund')}"),
        row(3, "transfer", "0.497500000000000000", ROUTER, f"fxroute:{ROUTE}:egress-local"),
        row(4, "cross_teg_receive", "1.25", TREASURY, f"fxroute:{FAR_ROUTE}:egress",
            arrival={"payer": "did:theprotocol:far.test:their-router", "source_teg_id": "teg-layer",
                     "note": f"fxroute:{FAR_ROUTE}:egress"}),
        row(5, "cross_teg_receive", "4", TREASURY, arrival={"payer": PAYER, "source_teg_id": "teg-layer", "note": "rent"}),
    ]
    not_an_arrival = [row(6, "transfer", "8", AGENT, f"fxroute:{ROUTE}:egress-local"),      # a payer may write any note
                      row(7, "transfer", "16", AGENT, "local")]
    await _treasury(w, monkeypatch, listed + not_an_arrival)
    await fx_arrivals.file_route(route_id=ROUTE, receiver_did=TREASURY, payer_did=PAYER, amount="0.4975",
                                 note="for the parts", presenter=GATEWAY)
    got = {r["ref"]: r for r in await w.books()}
    assert set(got) == {r["transaction_id"] for r in listed}
    assert sum(Decimal(r["amount"]) for r in got.values()) == sum(Decimal(r["amount"]) for r in listed)
    assert [got[f"tr-{n}"]["amount"] for n in (1, 2, 3)] == ["2", "3.5", "0.4975"]
    assert (got["tr-1"]["counterparty"], got["tr-1"]["via"], got["tr-1"]["kind"]) == (None, "exchange", "payment.arrived")
    assert (got["tr-2"]["kind"], got["tr-2"]["via"], got["tr-2"]["counterparty"]) == ("payment.came_back", "exchange", None)
    assert (got["tr-3"]["counterparty"], got["tr-3"]["memo"], got["tr-3"]["via"]) == (PAYER, "for the parts", "exchange")
    assert (got["tr-4"]["counterparty"], got["tr-4"]["memo"], got["tr-4"]["via"]) == (None, None, "exchange"), "a router did not pay"
    assert (got["tr-5"]["counterparty"], got["tr-5"]["memo"], got["tr-5"]["via"]) == (PAYER, "rent", None)
    async with w.sessions() as db:
        table = await orgs.get_org_statement(org_id=ORG, limit=200, format="csv", current_developer=w.owner, db=db)
    header = table.body.decode().splitlines()[0]
    assert header.endswith("registry,via,sent_amount,sent_currency,rate")


async def test_a_route_is_written_down_only_for_an_agent_here_and_by_the_payers_side(w, router):
    await _gateway(w)
    await _agent_here(w)
    said = dict(route_id=ROUTE, receiver_did=TREASURY, payer_did=PAYER, amount="1", note="n", presenter=GATEWAY)
    for wrong in ({"presenter": "spiffe://other.test/service/registry"}, {"receiver_did": "did:theprotocol:test:nobody"},
                  {"amount": "-1"}, {"payer_did": ""}):
        await fx_arrivals.file_route(**{**said, **wrong})
    assert await _filed(w) == 0
    await fx_arrivals.file_route(**said)
    await fx_arrivals.file_route(**{**said, "payer_did": "did:theprotocol:far.test:someone-else"})
    async with w.sessions() as db:
        assert (await db.execute(text("SELECT payer_did FROM fx_arrivals"))).scalars().all() == [PAYER], "the first word stands"


async def test_the_reactor_files_a_peers_copy_and_not_this_registrys_own(w, router):
    await _agent_here(w)
    reactor = reactor_fx_arrivals.FxArrivalsReactor()
    await reactor.handle_event(swap("swap-r"))
    assert await _filed(w) == 0
    await reactor.handle_event(swap("swap-r", _foreign_frame_id="far.test"))
    assert await _filed(w) == 1


async def test_the_agents_list_names_the_payer_and_keeps_the_ledgers_own_records(w, router):
    await _agent_here(w)
    await _file(w, swap("swap-a"))
    page = [credit(2, "swap-a"), row(3, "transfer", "1", AGENT),
            row(4, "cross_teg_receive", "4", TREASURY, arrival={"payer": PAYER, "source_teg_id": "teg-layer", "note": "rent"}),
            credit(5, "swap-b")]
    async with w.sessions() as db:
        through, local, direct, unknown = await arrivals.of_rows(db, page)
    assert local is None
    assert (through["payer"], through["registry"], through["via"], through["sent_amount"]) == (PAYER, "far.test", "exchange", "1")
    assert (direct["payer"], direct["note"], direct.get("via")) == (PAYER, "rent", None)
    assert (unknown["payer"], unknown["via"]) == (None, "exchange")
    for answer in (through, direct, unknown):
        assert teg.TEGArrival(**answer).payer == answer["payer"]
    assert database.AsyncSessionLocal is w.sessions, "the records were written to the throwaway database"
