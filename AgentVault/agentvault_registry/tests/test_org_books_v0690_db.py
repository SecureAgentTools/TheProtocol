"""V0690: an organization's books show what its two doors recorded, one row per movement, on a REAL PostgreSQL.

The audit rows are written by the real writer (services/admin_audit.log_admin_action) and the receipts by the real
post_org_receipt: rows made by hand are how the empty audit half stayed hidden.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import csv
import io
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.routers import organizations as orgs  # noqa: E402
from agentvault_registry.services import arrivals, chat_service, contact_policy, org_treasury  # noqa: E402
from agentvault_registry.services.admin_audit import log_admin_action  # noqa: E402
from agentvault_registry.services.org_room_events import FRAME_CCY, post_org_receipt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ORG = "org-books"
AGENT = "did:theprotocol:test:agent-one"


class World:
    def __init__(self, sessions, owner):
        self.sessions, self.owner = sessions, owner

    async def room(self):
        async with self.sessions() as db:
            await chat_service.open_org_room(db, orgs._member_actor(self.owner), ORG)

    async def wrote(self, kind, actor="7", **details):
        async with self.sessions() as db:
            await log_admin_action(db, action=kind, actor_id=actor, target_type="organization", target_id=ORG, details=details)

    async def receipt(self, kind, amount, ref, counterparty=AGENT):
        async with self.sessions() as db:
            await post_org_receipt(db, ORG, kind=kind, amount=amount, ref=ref, counterparty=counterparty)

    async def order(self, oid, status):
        async with self.sessions() as db:
            await db.execute(text("INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, status) "
                                  "VALUES (:i, :p, 'a task', 5, 'AVT', :s)"), {"i": oid, "p": AGENT, "s": status})
            await db.commit()

    async def books(self, limit=200):
        async with self.sessions() as db:
            return (await orgs.get_org_statement(org_id=ORG, limit=limit, format=None,
                                                 current_developer=self.owner, db=db))["rows"]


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


async def test_an_organization_without_a_room_sees_what_its_doors_recorded(w):
    await w.wrote("org.treasury_created", treasury_agent_did="did:t", newly_created=True)
    await w.wrote("org.treasury_created", treasury_agent_did="did:t", newly_created=False)      # the door called again
    await w.wrote("org.treasury_fund", agent_did=AGENT, amount="7.5", ref="orgfund.a")
    await w.wrote("org.treasury_sweep", dest_agent_did=AGENT, amount="2", ref="orgsweep.a")
    await w.order("gwo_one", "open")
    await w.wrote("org.work_order_posted", order_id="gwo_one", bounty="5", title="a task")
    rows = await w.books()
    assert [r["kind"] for r in rows] == ["org.work_order_posted", "org.treasury_sweep", "org.treasury_fund",
                                         "org.treasury_created"]
    posted, sweep, fund, created = rows
    assert (fund["amount"], fund["currency"], fund["counterparty"], fund["actor"]) == ("7.5", FRAME_CCY, AGENT, "7")
    assert (posted["amount"], posted["memo"], posted["ref"], posted["state"]) == ("5", "a task", "gwo_one", "held")
    assert (sweep["amount"], created["amount"], created["currency"]) == ("2", None, None)
    assert all(r["source"] == "audit" and r["at"].endswith("+00:00") for r in rows)


async def test_a_row_names_its_counterparty_by_card_and_its_order_by_the_task(w):
    """90-GD: the statement says names. A payment's audit row knows only the order and the DID."""
    await w.order("gwo_s", "settled")
    await w.wrote("org.work_order_settled", order_id="gwo_s", payout="5", worker_did="did:theprotocol:w")
    async with w.sessions() as db:
        await db.execute(text("INSERT INTO agent_cards (id, developer_id, agent_did, name, card_data, is_active, created_at, updated_at) "
                              "VALUES (gen_random_uuid(), :o, 'did:theprotocol:w', 'Harbor Clerk', '{}'::jsonb, true, now(), now())"),
                         {"o": w.owner.id})
        await db.commit()
    rows = await w.books()
    assert [(r["memo"], r["counterparty_name"], r["counterparty"]) for r in rows] == [("a task", "Harbor Clerk", "did:theprotocol:w")]


async def test_a_posted_order_says_what_became_of_it(w):
    for oid, status in (("gwo_c", "cancelled"), ("gwo_e", "expired"), ("gwo_s", "settled"), ("gwo_a", "awarded")):
        await w.order(oid, status)
        await w.wrote("org.work_order_posted", order_id=oid, bounty="5")
    assert {r["ref"]: r["state"] for r in await w.books()} == {
        "gwo_c": "returned", "gwo_e": "returned", "gwo_s": "paid", "gwo_a": "held"}


async def test_with_a_room_one_movement_is_one_row(w):
    await w.room()
    await w.order("gwo_s", "settled")
    await w.wrote("org.work_order_posted", order_id="gwo_s", bounty="5")
    await w.receipt("work.commissioned", "5", "orgwork-gwo_s", "did:worker")
    await w.wrote("org.work_order_settled", actor="did:agent", order_id="gwo_s", payout="5", worker_did="did:worker")
    await w.wrote("org.work_order_settled", actor="did:agent", order_id="gwo_s", payout="5", worker_did="did:worker")
    await w.wrote("org.treasury_fund", agent_did=AGENT, amount="3", ref="orgfund.a")
    await w.receipt("treasury.fund", "3", "orgfund.a")
    await w.wrote("org.treasury_fund", agent_did=AGENT, amount="3", ref="orgfund.a")            # a repeated request
    rows = await w.books()
    assert [(r["kind"], r["source"], r["actor"]) for r in rows] == [
        ("treasury.fund", "receipt", "7"), ("work.commissioned", "receipt", "did:agent"),
        ("org.work_order_posted", "audit", "7")]


async def test_a_payment_written_without_a_reference_takes_one_receipt_within_a_minute(w):
    await w.room()
    for n in (1, 2, 3):
        await w.wrote("org.treasury_fund", actor=str(n), agent_did=AGENT, amount="4.0")
    for ref in ("orgfund.1", "orgfund.2"):
        await w.receipt("treasury.fund", "4", ref)
    rows = await w.books()
    assert sorted(r["source"] for r in rows) == ["audit", "receipt", "receipt"]
    assert len({r["actor"] for r in rows}) == 3
    async with w.sessions() as db:                              # five minutes apart they are two movements each
        await db.execute(text("UPDATE security_audit_logs SET timestamp = timestamp - interval '5 minutes'"))
        await db.commit()
    assert sorted(r["source"] for r in await w.books()) == ["audit"] * 3 + ["receipt"] * 2


async def test_folded_and_repeated_rows_do_not_shorten_the_list(w):
    for n in range(3):
        await w.wrote("org.treasury_sweep", dest_agent_did=AGENT, amount="1", ref=f"orgsweep.{n}")
    for _ in range(3):                                          # the newest three rows are one movement
        await w.wrote("org.treasury_sweep", dest_agent_did=AGENT, amount="1", ref="orgsweep.2")
    assert [r["ref"] for r in await w.books(limit=3)] == ["orgsweep.2", "orgsweep.1", "orgsweep.0"]
    await w.room()
    for n in range(5):
        await w.wrote("org.treasury_fund", agent_did=AGENT, amount="1", ref=f"orgfund.{n}")
        await w.receipt("treasury.fund", "1", f"orgfund.{n}")
    assert [r["ref"] for r in await w.books(limit=3)] == ["orgfund.4", "orgfund.3", "orgfund.2"]


async def test_the_fund_door_writes_the_reference_its_receipt_carries(w, monkeypatch):
    async def moved(db, **kwargs):
        return {"ok": True}
    monkeypatch.setattr(org_treasury, "fund_agent_from_org", moved)
    await w.room()
    for _ in range(2):                                          # the same request twice
        async with w.sessions() as db:
            await orgs.fund_org_agent(orgs.OrgFundRequest(agent_did=AGENT, amount="6"), org_id=ORG, idempotency_key="k-1",
                                      current_developer=w.owner, db=db)
    rows = await w.books()
    assert [(r["kind"], r["source"], r["actor"]) for r in rows] == [("treasury.fund", "receipt", str(w.owner.id))]


async def test_the_saved_file_keeps_a_title_as_text(w):
    """V0691 90-SM C16: a title somebody chose is text in the saved file, an amount stays a number."""
    await w.order("gwo_one", "open")
    await w.wrote("org.work_order_posted", order_id="gwo_one", bounty="-5.25", title="=1+1")
    async with w.sessions() as db:
        saved = await orgs.get_org_statement(org_id=ORG, limit=200, format="csv", current_developer=w.owner, db=db)
    (line,) = list(csv.DictReader(io.StringIO(saved.body.decode())))
    assert (line["memo"], line["amount"], line["ref"]) == ("'=1+1", "-5.25", "gwo_one")


# ── V0691 91-AR: what reached the treasury from another registry ───────────────────────────────────

TREASURY = "did:theprotocol:test:treasury"
FAR = "did:theprotocol:far.test:client"


def _arrival(n, amount, **more):
    return {"transaction_id": f"tr-{n}", "transaction_type": "cross_teg_receive", "sender_agent_id": TREASURY,
            "receiver_agent_id": TREASURY, "amount": amount, "fee_amount": "0.1", "timestamp": f"2027-01-0{n}T10:00:00Z", **more}


async def _treasury(w, monkeypatch, listed):
    """The organization's money account and what the ledger answers for it (the ledger itself is not here)."""
    async with w.sessions() as db:
        db.add(models.Agent(did=TREASURY, client_id="books-treasury", hashed_client_secret="x", creator_developer_id=w.owner.id))
        await db.execute(text("UPDATE organizations SET treasury_agent_did = :d WHERE id = :o"), {"d": TREASURY, "o": ORG})
        await db.commit()

    async def answer(agent_id, did, limit=200, purpose=None):
        assert did == TREASURY and purpose == "read_balance"
        if isinstance(listed, Exception):
            raise listed
        return listed

    monkeypatch.setattr(contact_policy, "_teg_transactions", answer)


async def test_a_payment_from_another_registry_stands_in_the_books_with_its_payer_and_order(w, monkeypatch):
    record = {"payer": FAR, "source_teg_id": "teg-layer", "note": "guildref:gwo_0123456789abcdef01234567:xf"}
    await _treasury(w, monkeypatch, [
        _arrival(3, "4", sender_agent_id="teg:system:cross_frame_escrow"),
        _arrival(2, "9.5", arrival=record),
        {**_arrival(1, "1"), "transaction_type": "transfer", "sender_agent_id": AGENT},        # a local payment: not this list's
    ])
    back, came = await w.books()
    assert (came["source"], came["kind"], came["amount"], came["counterparty"], came["ref"]) == ("ledger", "payment.arrived", "9.5", FAR, "tr-2")
    assert came["memo"] == record["note"] and came["registry"] == "far.test" and came["work"]["here"] is False
    assert (back["kind"], back["counterparty"], back["memo"]) == ("payment.came_back", None, None)


async def test_a_number_the_other_records_name_is_listed_once(w, monkeypatch):
    await w.wrote("org.treasury_fund", agent_did=AGENT, amount="9.5", ref="tr-2")
    await _treasury(w, monkeypatch, [_arrival(2, "9.5")])
    rows = await w.books()
    assert [(r["source"], r["ref"]) for r in rows] == [("audit", "tr-2")]


async def test_a_ledger_that_cannot_be_read_leaves_the_rest_and_says_so(w, monkeypatch):
    await w.wrote("org.treasury_fund", agent_did=AGENT, amount="1", ref="orgfund.a")
    await _treasury(w, monkeypatch, RuntimeError("teg transactions 503"))
    async with w.sessions() as db:
        answer = await orgs.get_org_statement(org_id=ORG, limit=200, format=None, current_developer=w.owner, db=db)
        table = await orgs.get_org_statement(org_id=ORG, limit=200, format="csv", current_developer=w.owner, db=db)
    assert answer["ledger_unread"] is True and [r["ref"] for r in answer["rows"]] == ["orgfund.a"]
    assert "are missing from this table" in table.body.decode()


async def test_the_saved_table_ends_with_the_registry_column(w, monkeypatch):
    await _treasury(w, monkeypatch, [_arrival(2, "9.5", arrival={"payer": FAR, "source_teg_id": "teg-layer", "note": "=1+1"})])
    async with w.sessions() as db:
        table = await orgs.get_org_statement(org_id=ORG, limit=200, format="csv", current_developer=w.owner, db=db)
    header, row = list(csv.reader(io.StringIO(table.body.decode())))[:2]
    assert header[-5:] == ["registry", "via", "sent_amount", "sent_currency", "rate"], "new columns come last"
    assert row[header.index("registry")] == "far.test"
    assert row[header.index("memo")] == "'=1+1", "a payer's note is another person's word: never a formula"


async def test_names_that_cannot_be_read_never_fail_the_books(w, monkeypatch):
    """A failed statement leaves Postgres's transaction unusable unless it ran under a savepoint of its own."""
    async def broken(db):
        await db.execute(text("SELECT nothing FROM no_such_table"))

    monkeypatch.setattr(arrivals.peer_identity, "peer_rows", broken)
    await w.wrote("org.treasury_fund", agent_did=AGENT, amount="1", ref="orgfund.a")
    await _treasury(w, monkeypatch, [_arrival(2, "9.5", arrival={"payer": FAR, "source_teg_id": "teg-layer", "note": "hello"})])
    rows = await w.books()
    assert sorted(r["ref"] for r in rows) == ["orgfund.a", "tr-2"]
    assert [r["registry"] for r in rows if r["source"] == "ledger"] == ["far.test"]      # the domain stands for the name
