"""V0669 T1b (order gwo_4e6a7cce; T1's census, tests/test_agent_spend_census_v0669.py): the three money doors that escrowed an
agent's units without the agent's IRONKEY spend policy apply it before any money moves, on a REAL Postgres through the
routes' own functions (asyncpg).

  1. POST /api/v1/contracts/templates/{tid}/purchase (routers/contract_templates.py::purchase_template): the buyer's policy, when the
     purchase's record is first written ('pending', before the deposit; 'done' after the payout, migration 0243); a recorded
     purchase finishes from its record and is not asked again (session-code's review, seq 6230), and only 'done' counts as bought.
  2. POST /api/v1/workflow-templates/{tid}/purchase (services/workflow_templates.py::Library.purchase, DbStore.spend_check): the
     buyer's policy, a first-attempt gate before the purchase's record exists, so a refusal leaves no record.
  3. POST /api/v1/contracts/{cid}/accept (routers/contracts.py::_do_accept): the escrow draws on the CLIENT at the provider's
     accept. 89-LH: the amount was asked when the offer was made (contracts_v2.mint_contract); the accept asks only what
     the client's policy says about this receiver, before anything is claimed.

Each door: a capped agent above its cap is refused 403 before the escrow; within its cap it goes through (the control); with
no policy it is unchanged; with AGENT_RBAC_MODE=off it is byte-inert. The escrow's legs are recorded, every row is real SQL.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
Skipped, never silently passed.
"""
from __future__ import annotations

import asyncio

import datetime as dt
import os
import types
from decimal import Decimal
from urllib.parse import urlparse

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)

WORKFLOW_DDL = (
    "CREATE TABLE workflow_templates (id VARCHAR(32) PRIMARY KEY, slug VARCHAR(120) NOT NULL, title VARCHAR(200) NOT NULL, summary VARCHAR(500), "
    "kind VARCHAR(20) NOT NULL DEFAULT 'migration', from_kind VARCHAR(20), to_kind VARCHAR(20), owner_agent_did VARCHAR(120) NOT NULL, source_org_id VARCHAR(64), "
    "visibility VARCHAR(12) NOT NULL DEFAULT 'private', pricing_model VARCHAR(12) NOT NULL DEFAULT 'free', price NUMERIC(38,10), price_currency VARCHAR(12), "
    "fork_share_bps INTEGER NOT NULL DEFAULT 2000, forked_from_template_id VARCHAR(32), forked_from_version INTEGER, current_version_id VARCHAR(32), "
    "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), CONSTRAINT uq_wtpl_owner_slug UNIQUE (owner_agent_did, slug))",
    "CREATE TABLE workflow_template_purchases (id BIGSERIAL PRIMARY KEY, template_id VARCHAR(32) NOT NULL REFERENCES workflow_templates(id) ON DELETE CASCADE, "
    "buyer_did VARCHAR(120) NOT NULL, price NUMERIC(38,10) NOT NULL, share NUMERIC(38,10) NOT NULL DEFAULT 0, currency VARCHAR(12), author_did VARCHAR(120) NOT NULL, "
    "parent_did VARCHAR(120), status VARCHAR(8) NOT NULL DEFAULT 'pending', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), done_at TIMESTAMPTZ, "
    "CONSTRAINT uq_wtpl_purchase UNIQUE (template_id, buyer_did), CONSTRAINT ck_wtpl_purchase_status CHECK (status IN ('pending', 'done')), "
    "CONSTRAINT ck_wtpl_purchase_amounts CHECK (price > 0 AND share >= 0 AND share <= price), "
    "CONSTRAINT ck_wtpl_purchase_parent CHECK (share = 0 OR parent_did IS NOT NULL))",
)


@pytest.fixture()
async def world(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from agentvault_registry import models
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        # the two columns migration 0148 adds to the spend policy (the model does not declare them; check_spend_policy reads them)
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS rate_per_hour INTEGER"))
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN IF NOT EXISTS geo_allow VARCHAR[]"))
        # migration 0129's server default (the model's is client-side; contracts_v2 writes milestones in raw SQL)
        await c.execute(text("ALTER TABLE contract_milestones ALTER COLUMN status SET DEFAULT 'pending'"))
        for ddl in WORKFLOW_DDL:
            await c.execute(text(ddl))
        # the table migration 0118 creates (no ORM model): the offers' list reads a client's record from it
        await c.execute(text(
            "CREATE TABLE IF NOT EXISTS guild_travel_credentials (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40) NOT NULL, "
            "host_registry VARCHAR(300) NOT NULL, worker_did VARCHAR(120) NOT NULL, poster_did VARCHAR(120) NOT NULL, stars INTEGER, "
            "bounty NUMERIC(30, 10), currency VARCHAR(12), bundle JSONB NOT NULL, pubkey_id VARCHAR(32), "
            "verified BOOLEAN NOT NULL DEFAULT FALSE, received_at TIMESTAMPTZ NOT NULL DEFAULT now())"))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    then = NOW - dt.timedelta(days=60)
    async with maker() as s:
        for dev_id, name in ((1, "Buyer"), (2, "Author")):
            s.add(models.Developer(id=dev_id, name=name, email=f"dev{dev_id}@example.invalid", hashed_password="x", is_verified=True, profile_visibility="public",
                                   admin_treasury=False, admin_support=False, admin_enforcement=False, admin_federation=False, admin_platform=False,
                                   agents_unlisted_by_default=False, is_suspended=False, provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        for did, dev_id in (("did:theprotocol:buyer-0669", 1), ("did:theprotocol:author-0669", 2), ("did:theprotocol:provider-0669", 2)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-8:]}", hashed_client_secret="x", creator_developer_id=dev_id, status="active", created_at=then,
                               enforcement_status="active", reputation_bond_status="none", mtls_enabled=False, is_canary=False, bears_corner_flare=False,
                               bears_encirclement_flare=False))
        await s.commit()
    yield maker
    # V0690: a step sends its notices after its commit, in tasks of their own; they are let finish (or the drop deadlocks with their reads)
    left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    if left:
        await asyncio.wait(left, timeout=10)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


BUYER, AUTHOR = "did:theprotocol:buyer-0669", "did:theprotocol:author-0669"


class Money:
    """The escrow's legs recorded instead of moved; everything else is real SQL. deposit_fails: one outcome per deposit call
    (a status = refused before anything moved; "took" = the deposit moved and its answer was lost; "lost" = no answer, and
    nothing moved); payout_fails: payouts to fail before one goes through; payout_lost: payouts that move and lose their
    answer. The ledger's rows are the legs recorded; no key dedupes anything, as after a day. unreadable: the rows cannot
    be read."""
    def __init__(self):
        self.deposits, self.payouts = [], []
        self.deposit_fails, self.payout_fails, self.payout_lost = [], 0, 0
        self.unreadable = False


@pytest.fixture()
def money(monkeypatch, world):
    from agentvault_registry.services import escrow, contract_settlement as cs
    m = Money()

    async def deposit(did, amount, ref, *a, **k):
        outcome = m.deposit_fails.pop(0) if m.deposit_fails else None
        if isinstance(outcome, int):
            raise escrow.EscrowError(outcome, "escrow deposit failed: insufficient balance")
        if outcome == "lost":
            raise escrow.EscrowError(502, "escrow deposit failed: no answer")
        m.deposits.append((did, Decimal(str(amount)), ref))
        if outcome == "took":
            raise escrow.EscrowError(502, "escrow deposit failed: the ledger's answer was lost")

    async def payout(db, did, amount, ref, *a, **k):
        if m.payout_fails:
            m.payout_fails -= 1
            raise HTTPException(503, "the ledger dropped the connection")
        m.payouts.append((did, Decimal(str(amount)), ref))
        if m.payout_lost:
            m.payout_lost -= 1
            raise HTTPException(503, "the payout's answer was lost")

    async def moved_under(db, refs):
        from agentvault_registry.services.forensic_readers import ReadFailed
        if m.unreadable:
            raise ReadFailed("TEG rows: no answer")
        wanted, shown = set(refs), {}
        for _did, amount, ref in m.deposits + m.payouts:
            if ref in wanted:
                shown[ref] = shown.get(ref, Decimal(0)) + amount
        return shown

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(escrow, "moved_under", moved_under)
    monkeypatch.setattr(escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(escrow, "escrow_payout", payout)
    monkeypatch.setattr(cs, "emit", lambda *a, **k: None)
    monkeypatch.setenv("CONTRACT_TEMPLATES_ENABLED", "true")
    monkeypatch.setenv("WORKFLOW_TEMPLATES_ENABLED", "true")
    monkeypatch.setattr("agentvault_registry.services.enforcement_propagation.gate", nothing)
    monkeypatch.setattr("agentvault_registry.services.reputation_bond.gate", nothing)
    return m


async def _agent(maker, did):
    from agentvault_registry import models
    async with maker() as s:
        return await s.get(models.Agent, (await s.execute(text("SELECT id FROM agents WHERE did=:d"), {"d": did})).scalar())


async def _cap(maker, did, cap):
    async with maker() as s:
        await s.execute(text("INSERT INTO agent_spend_policies (agent_did, max_per_tx, counterparty_mode) VALUES (:d, :c, 'any')"),
                        {"d": did, "c": cap})
        await s.commit()


async def _count(maker, sql, **params):
    async with maker() as s:
        return (await s.execute(text(sql), params)).scalar()


# --- 1. a contract template's purchase ---------------------------------------------------------------------------------------------

async def _contract_template(maker, tid, price):
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO contract_templates (id, slug, title, owner_agent_did, contract_type, visibility, pricing_model, price, price_currency, "
            "royalty_bps, verified, usage_count) VALUES (:t, :t, 'A template', 'did:theprotocol:author-0669', 'work_order', 'public', 'purchase', :p, 'ECU', 0, false, 0)"),
            {"t": tid, "p": price})
        await s.commit()


async def _buy_contract_template(maker, tid, did="did:theprotocol:buyer-0669"):
    from agentvault_registry.routers import contract_templates as CT
    agent = await _agent(maker, did)
    async with maker() as s:
        return await CT.purchase_template(tid, agent=agent, db=s)


async def test_a_capped_buyer_cannot_buy_a_contract_template_above_its_cap_and_nothing_is_escrowed(world, money, monkeypatch):
    """RED before: 200, the buyer's units escrowed and paid to the author (the door had no spend check)."""
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _contract_template(world, "ctpl_a", 20)
    with pytest.raises(HTTPException) as e:
        await _buy_contract_template(world, "ctpl_a")
    assert e.value.status_code == 403 and "Agent spend policy violation" in str(e.value.detail), e.value.detail
    assert money.deposits == [] and money.payouts == []
    assert await _count(world, "SELECT count(*) FROM contract_template_purchases") == 0


async def test_control_within_its_cap_the_buyer_buys_the_contract_template(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _contract_template(world, "ctpl_b", 8)
    res = await _buy_contract_template(world, "ctpl_b")
    assert res["ok"] is True and [d[:2] for d in money.deposits] == [("did:theprotocol:buyer-0669", Decimal("8"))]
    assert await _count(world, "SELECT count(*) FROM contract_template_purchases") == 1
    assert await _count(world, "SELECT status FROM contract_template_purchases WHERE done_at IS NOT NULL") == "done"


async def test_with_no_policy_or_rbac_off_the_contract_template_purchase_is_unchanged(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _contract_template(world, "ctpl_c", 1000)
    assert (await _buy_contract_template(world, "ctpl_c"))["ok"] is True
    monkeypatch.setenv("AGENT_RBAC_MODE", "off")
    await _cap(world, "did:theprotocol:provider-0669", 10)
    await _contract_template(world, "ctpl_d", 20)
    assert (await _buy_contract_template(world, "ctpl_d", did="did:theprotocol:provider-0669"))["ok"] is True


async def test_a_purchase_whose_payout_failed_finishes_from_its_record_without_asking_the_policy_again(world, money, monkeypatch):
    """session-code's review (seq 6230). RED before the record: the payout failed after the deposit, nothing was recorded, so the
    retry was a new purchase that asked the policy again and was refused, with the price already in the treasury."""
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, BUYER, 10)
    await _contract_template(world, "ctpl_r", 8)
    money.payout_fails = 1
    with pytest.raises(HTTPException):
        await _buy_contract_template(world, "ctpl_r")
    async with world() as s:          # the policy would refuse the price now (as when the one-time approval is used up)
        await s.execute(text("UPDATE agent_spend_policies SET max_per_tx = 5 WHERE agent_did = :d"), {"d": BUYER})
        await s.commit()
    res = await _buy_contract_template(world, "ctpl_r")
    assert res["ok"] is True and Decimal(res["price"]) == Decimal("8"), res
    assert {d[2] for d in money.deposits} == {f"ctpl:ctpl_r:{BUYER}:in"}       # one key: the TEG moves it once
    assert [p[:2] for p in money.payouts] == [(AUTHOR, Decimal("8"))]
    assert await _count(world, "SELECT status FROM contract_template_purchases WHERE template_id = 'ctpl_r'") == "done"


async def test_a_second_press_on_a_bought_contract_template_moves_nothing_more(world, money, monkeypatch):
    """92-UK: the purchase reads no Idempotency-Key; the one record per template and buyer holds the second press."""
    await _contract_template(world, "ctpl_2x", 8)
    assert (await _buy_contract_template(world, "ctpl_2x"))["ok"] is True
    again = await _buy_contract_template(world, "ctpl_2x")
    assert again == {"ok": True, "already": "purchased"}, again
    assert len(money.deposits) == 1 and len(money.payouts) == 1, (money.deposits, money.payouts)


async def test_a_payout_that_failed_leaves_the_record_pending_and_a_502(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _contract_template(world, "ctpl_q", 8)
    money.payout_fails = 1
    with pytest.raises(HTTPException) as e:
        await _buy_contract_template(world, "ctpl_q")
    assert e.value.status_code == 502 and "recorded at 8" in str(e.value.detail), e.value.detail
    assert await _count(world, "SELECT status FROM contract_template_purchases WHERE template_id = 'ctpl_q'") == "pending"


async def test_a_deposit_refused_before_anything_moved_leaves_no_record(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _contract_template(world, "ctpl_n", 8)
    money.deposit_fails = [400]
    with pytest.raises(HTTPException) as e:
        await _buy_contract_template(world, "ctpl_n")
    assert e.value.status_code == 402 and money.deposits == [] and money.payouts == []
    assert await _count(world, "SELECT count(*) FROM contract_template_purchases") == 0
    assert (await _buy_contract_template(world, "ctpl_n"))["ok"] is True        # a later attempt is a first attempt again


async def test_an_unconfirmed_deposit_keeps_the_record_and_the_retry_pays_the_recorded_price(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _contract_template(world, "ctpl_u", 8)
    money.deposit_fails = ["took"]
    with pytest.raises(HTTPException) as e:
        await _buy_contract_template(world, "ctpl_u")
    assert e.value.status_code == 502, e.value.detail
    async with world() as s:          # the author changes the price meanwhile
        await s.execute(text("UPDATE contract_templates SET price = 20 WHERE id = 'ctpl_u'"))
        await s.commit()
    res = await _buy_contract_template(world, "ctpl_u")
    assert Decimal(res["price"]) == Decimal("8") and [p[:2] for p in money.payouts] == [(AUTHOR, Decimal("8"))]
    assert {d[2] for d in money.deposits} == {f"ctpl:ctpl_u:{BUYER}:in"} and {d[1] for d in money.deposits} == {Decimal("8")}


async def _refused_buy(world, tid):
    with pytest.raises(HTTPException) as e:
        await _buy_contract_template(world, tid)
    return e.value


async def _records(world, tid):
    return await _count(world, "SELECT count(*) FROM contract_template_purchases WHERE template_id = :t", t=tid)


async def test_a_repeat_after_the_key_is_forgotten_takes_the_price_once(world, money):
    """90-HS: the deposit landed, its answer was lost, and the retry comes after the ledger forgot the key. RED before: a second
    deposit (two times the price taken from the buyer)."""
    await _contract_template(world, "ctpl_s", 8)
    money.deposit_fails = ["took"]
    assert (await _refused_buy(world, "ctpl_s")).status_code == 502
    assert (await _buy_contract_template(world, "ctpl_s"))["ok"] is True
    assert [d[1:] for d in money.deposits] == [(Decimal("8"), f"ctpl:ctpl_s:{BUYER}:in")]
    assert [p[:2] for p in money.payouts] == [(AUTHOR, Decimal("8"))]


async def test_a_repeat_after_a_payout_that_landed_pays_the_author_once(world, money):
    await _contract_template(world, "ctpl_t", 8)
    money.payout_lost = 1
    assert (await _refused_buy(world, "ctpl_t")).status_code == 502
    assert (await _buy_contract_template(world, "ctpl_t"))["ok"] is True
    assert len(money.deposits) == 1 and [p[:2] for p in money.payouts] == [(AUTHOR, Decimal("8"))]
    assert await _count(world, "SELECT status FROM contract_template_purchases WHERE template_id = 'ctpl_t'") == "done"


async def test_where_the_ledger_shows_nothing_a_repeats_refusal_ends_the_record(world, money):
    """The first send never arrived; the retry is refused. The rows show nothing under the reference, so nothing is left to finish."""
    await _contract_template(world, "ctpl_v", 8)
    money.deposit_fails = ["lost", 403]
    assert (await _refused_buy(world, "ctpl_v")).status_code == 502
    assert (await _refused_buy(world, "ctpl_v")).status_code == 402
    assert money.deposits == [] and money.payouts == [] and await _records(world, "ctpl_v") == 0


@pytest.mark.parametrize("why,status", [("unreadable", 503), ("another amount", 409)])
async def test_a_repeat_sends_nothing_where_the_ledger_cannot_say(world, money, why, status):
    await _contract_template(world, "ctpl_w", 8)
    money.deposit_fails = ["took"]
    assert (await _refused_buy(world, "ctpl_w")).status_code == 502
    if why == "unreadable":
        money.unreadable = True
    else:
        money.deposits[0] = (money.deposits[0][0], Decimal("5"), money.deposits[0][2])
    assert (await _refused_buy(world, "ctpl_w")).status_code == status
    assert len(money.deposits) == 1 and money.payouts == [] and await _records(world, "ctpl_w") == 1


async def test_a_workflow_templates_repeat_after_the_key_is_forgotten_takes_the_price_once(world, money, monkeypatch):
    from agentvault_registry.services import funds_hold, workflow_templates as wt

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(funds_hold, "payout_wait", nothing)
    await _workflow_template(world, "wt_old", 8)
    money.deposit_fails = ["took"]

    async def buy():
        async with world() as s:
            return await wt.Library(wt.store_for(s)).purchase({"kind": "agent", "did": BUYER, "org": None}, "wt_old")
    with pytest.raises(wt.LibraryRefusal) as e:
        await buy()
    assert e.value.status == 502
    money.unreadable = True
    with pytest.raises(wt.LibraryRefusal) as e:
        await buy()
    assert (e.value.status, e.value.code) == (503, "ledger_unread") and len(money.deposits) == 1
    money.unreadable = False
    assert (await buy())["ok"] is True
    assert [d[1] for d in money.deposits] == [Decimal("8")] and [p[:2] for p in money.payouts] == [(AUTHOR, Decimal("8"))]


async def test_only_a_paid_purchase_counts_as_bought(world, money, monkeypatch):
    """A pending record grants nothing: not the paid template's terms, not instantiate (402), for the agent nor its developer."""
    from agentvault_registry.routers import contract_templates as CT
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _contract_template(world, "ctpl_p", 8)
    async with world() as s:
        await s.execute(text("INSERT INTO contract_template_versions (id, template_id, version, content_hash, published_at) "
                             "VALUES ('ctpv_p1', 'ctpl_p', 1, 'h', now())"))
        await s.execute(text("UPDATE contract_templates SET current_version_id = 'ctpv_p1' WHERE id = 'ctpl_p'"))
        await s.execute(text("INSERT INTO contract_template_purchases (template_id, buyer_did, price, currency, status) "
                             "VALUES ('ctpl_p', :b, 8, 'ECU', 'pending')"), {"b": BUYER})
        await s.commit()

    async def holds():
        async with world() as s:
            t = await CT._load_tpl(s, "ctpl_p")
            return (await CT._holds_paid_template(s, t, {"kind": "agent", "agent_did": BUYER}),
                    await CT._holds_paid_template(s, t, {"kind": "developer", "developer": types.SimpleNamespace(id=1)}))

    async def instantiate():
        agent = await _agent(world, BUYER)
        async with world() as s:
            return await CT.instantiate_template("ctpl_p", CT.InstantiateIn(), request=types.SimpleNamespace(headers={}),
                                                 agent=agent, db=s)
    assert await holds() == (False, False)
    with pytest.raises(HTTPException) as e:
        await instantiate()
    assert e.value.status_code == 402, e.value.detail
    await _buy_contract_template(world, "ctpl_p")                      # the retry finishes the recorded purchase
    assert await holds() == (True, True)
    out = await instantiate()                                          # the paid purchase opens instantiate, at its price
    assert out["client_did"] == BUYER and Decimal(out["template_price_paid"]) == Decimal("8"), out


# --- migration 0243 on the 0131 table -------------------------------------------------------------------------------------------------

async def test_0243_marks_every_earlier_receipt_paid_and_its_downgrade_keeps_only_those():
    """Every receipt before 0243 was written after both legs moved: 'done', done_at its created_at. A new row says nothing and
    is 'pending'; a status outside the two is refused; the downgrade removes the pending rows and the two columns."""
    import importlib.util
    import pathlib
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import create_async_engine
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0243_ctpl_purchase_status.py"
    spec = importlib.util.spec_from_file_location("m0243", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert urlparse(PG).path.lstrip("/").startswith("test_")
    engine = create_async_engine(PG)

    async def run(fn):
        def go(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                getattr(mod, fn)()
        async with engine.begin() as c:
            await c.run_sync(go)

    async def columns():
        async with engine.connect() as c:
            return await c.run_sync(lambda sc: sorted(col["name"] for col in sa_inspect(sc).get_columns("contract_template_purchases")))
    try:
        async with engine.begin() as c:
            await c.execute(text("DROP SCHEMA public CASCADE"))
            await c.execute(text("CREATE SCHEMA public"))
            await c.execute(text("CREATE TABLE contract_templates (id VARCHAR(44) PRIMARY KEY)"))
            await c.execute(text(          # 0131's table, as it stands on every registry before 0243
                "CREATE TABLE contract_template_purchases (id BIGSERIAL PRIMARY KEY, template_id VARCHAR(44) NOT NULL "
                "REFERENCES contract_templates(id) ON DELETE CASCADE, buyer_did VARCHAR(120) NOT NULL, price NUMERIC(30,10) NOT NULL, "
                "currency VARCHAR(12) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                "CONSTRAINT uq_ctpl_purchase_once UNIQUE (template_id, buyer_did))"))
            await c.execute(text("INSERT INTO contract_templates (id) VALUES ('ctpl_old'), ('ctpl_new')"))
            await c.execute(text("INSERT INTO contract_template_purchases (template_id, buyer_did, price, currency, created_at) "
                                 "VALUES ('ctpl_old', 'did:theprotocol:a', 5, 'ECU', '2026-10-01T10:00:00Z')"))
        await run("upgrade")
        async with engine.begin() as c:
            old = (await c.execute(text("SELECT status, done_at = created_at FROM contract_template_purchases"))).one()
            assert tuple(old) == ("done", True), old
            await c.execute(text("INSERT INTO contract_template_purchases (template_id, buyer_did, price, currency) "
                                 "VALUES ('ctpl_new', 'did:theprotocol:a', 5, 'ECU')"))
            assert (await c.execute(text("SELECT status FROM contract_template_purchases WHERE template_id = 'ctpl_new'"))).scalar() == "pending"
        with pytest.raises(IntegrityError):
            async with engine.begin() as c:
                await c.execute(text("UPDATE contract_template_purchases SET status = 'paid' WHERE template_id = 'ctpl_new'"))
        await run("downgrade")
        async with engine.begin() as c:
            left = (await c.execute(text("SELECT template_id FROM contract_template_purchases"))).scalars().all()
        assert left == ["ctpl_old"] and "status" not in await columns() and "done_at" not in await columns()
    finally:
        async with engine.begin() as c:
            await c.execute(text("DROP SCHEMA public CASCADE"))
            await c.execute(text("CREATE SCHEMA public"))
        await engine.dispose()


# --- 2. a workflow template's purchase ---------------------------------------------------------------------------------------------

async def _workflow_template(maker, tid, price):
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO workflow_templates (id, slug, title, owner_agent_did, visibility, pricing_model, price, price_currency) "
            "VALUES (:t, :t, 'A workflow', 'did:theprotocol:author-0669', 'public', 'purchase', :p, 'ECU')"), {"t": tid, "p": price})
        await s.commit()


async def _buy_workflow_template(maker, tid, did="did:theprotocol:buyer-0669"):
    from agentvault_registry.routers import workflow_templates as WT
    agent = await _agent(maker, did)
    async with maker() as s:
        return await WT.purchase_template(tid, agent=agent, db=s)


def _body(res):
    import json
    return (res.status_code, json.loads(res.body)) if hasattr(res, "status_code") else (200, res)


async def test_a_capped_buyer_cannot_buy_a_workflow_template_above_its_cap_and_no_pending_purchase_is_left(world, money, monkeypatch):
    """RED before: 200, the buyer's units escrowed and the purchase recorded done (the store's deposit had no spend check)."""
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _workflow_template(world, "wtpl_a", 20)
    status, body = _body(await _buy_workflow_template(world, "wtpl_a"))
    assert status == 403 and body["code"] == "spend_policy" and "Agent spend policy violation" in body["detail"], body
    assert money.deposits == [] and money.payouts == []
    assert await _count(world, "SELECT count(*) FROM workflow_template_purchases") == 0     # withdrawn: nothing to finish


async def test_control_within_its_cap_the_buyer_buys_the_workflow_template(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _workflow_template(world, "wtpl_b", 8)
    status, body = _body(await _buy_workflow_template(world, "wtpl_b"))
    assert status == 200 and body["ok"] is True, body
    assert [d[:2] for d in money.deposits] == [("did:theprotocol:buyer-0669", Decimal("8"))]
    assert await _count(world, "SELECT count(*) FROM workflow_template_purchases WHERE status = 'done'") == 1


async def test_with_rbac_off_the_workflow_template_purchase_is_byte_inert(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "off")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _workflow_template(world, "wtpl_c", 20)
    status, body = _body(await _buy_workflow_template(world, "wtpl_c"))
    assert status == 200 and body["ok"] is True, body


# --- 3. the v1 contract accept: the client's units, escrowed at the provider's accept -------------------------------------------

async def _contract(maker, cid, total):
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO contracts (id, contract_type, origin_surface, client_did, title, currency, total_amount, fee_bps, status, created_at, "
            "updated_at) VALUES (:c, 'work_order', 'direct', 'did:theprotocol:buyer-0669', 'A job', 'ECU', :t, 0, 'offered', now(), now())"),
            {"c": cid, "t": total})
        await s.commit()


async def _accept(maker, cid, monkeypatch):
    from agentvault_registry.routers import contracts as C
    ContractAccept = C.ContractAccept

    async def purse(db, agent, request):
        return agent, agent.did

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr("agentvault_registry.services.spawn_anchor.resolve_spend_purse_agent", purse)
    monkeypatch.setattr(C, "_patch_terms", nothing)
    monkeypatch.setattr(C, "_emit_legacy", nothing)              # the ledger's own events: not this door's subject
    monkeypatch.setattr(C, "_fire_contract_webhook", lambda *a, **k: None)
    monkeypatch.setattr("agentvault_registry.services.deal_thread_events.post_accepted", nothing)
    provider = await _agent(maker, "did:theprotocol:provider-0669")
    async with maker() as s:
        return await C.accept_contract(cid, ContractAccept(upgrader_agent_did="did:theprotocol:provider-0669"), request=types.SimpleNamespace(headers={}),
                                       db=s, current_agent=provider)


async def test_the_accept_does_not_ask_the_amount_a_second_time(world, money, monkeypatch):
    """89-LH: the amount counts once, when the offer is made (a day's limit counts commitments, routers/contracts_v2.py::
    mint_contract); the accept asks only whether the client may commit units to this receiver."""
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _contract(world, "ctr_a", 20)                  # an offer that stands: its amount was asked when it was made
    await _accept(world, "ctr_a", monkeypatch)
    assert [d[:2] for d in money.deposits] == [("did:theprotocol:buyer-0669", Decimal("20"))]


async def test_a_client_that_allows_other_receivers_only_is_not_drawn_on_and_the_offer_stays(world, money, monkeypatch):
    """The provider is told no more than that the client cannot."""
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    async with world() as s:
        await s.execute(text("INSERT INTO agent_spend_policies (agent_did, counterparty_mode, counterparty_allow) "
                             "VALUES ('did:theprotocol:buyer-0669', 'allowlist', ARRAY['did:theprotocol:author-0669'])"))
        await s.commit()
    await _contract(world, "ctr_a", 4)
    with pytest.raises(HTTPException) as e:
        await _accept(world, "ctr_a", monkeypatch)
    assert (e.value.status_code, e.value.detail) == (403, "The client cannot commit units to this provider.")
    assert money.deposits == []
    assert await _count(world, "SELECT status FROM contracts WHERE id = 'ctr_a'") == "offered"
    assert await _count(world, "SELECT provider_did FROM contracts WHERE id = 'ctr_a'") is None
    assert await _count(world, "SELECT count(*) FROM contract_events WHERE contract_id = 'ctr_a'") == 0     # nothing was claimed


async def test_control_within_the_clients_cap_the_accept_escrows_once(world, money, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    await _cap(world, "did:theprotocol:buyer-0669", 10)
    await _contract(world, "ctr_b", 8)
    await _accept(world, "ctr_b", monkeypatch)
    assert [d[:2] for d in money.deposits] == [("did:theprotocol:buyer-0669", Decimal("8"))]
    assert await _count(world, "SELECT status FROM contracts WHERE id = 'ctr_b'") == "agreed"
