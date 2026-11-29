"""V0674 74-HB (order gwo_2ac332a4e6cf56fdacc0d7ea and its amendment): the fleet's LOCKED shows what is HELD, each kind read from its own store,
on a REAL PostgreSQL through the REAL route (GET /developers/me/teg-summary, routers/developers.get_teg_summary). Display only: nothing moves.

Measured on EU before (work room seq 1164-1165): LOCKED read agents.staked_balance alone (voting locks; staking is out), 0 for a fleet whose
agents held 3,000 ECU in reputation bonds.

Pinned (the order's list, as the code defines each kind):
  - bonds: locked, and matured until reclaimed, counted for the agent whose wallet they return to (funder_did, else the bonded agent); a bond
    the treasury funded is the treasury's (its release pays nobody), never the fleet's; released, forfeited and voided bonds hold nothing;
  - AGORA buy orders: escrow_amount - matched_notional - escrow_refunded (services/exchange_passport's definition of held), never negative;
  - Guild escrow the agent's OWN wallet funded: bounties of orders it posted while escrowed (open, awarded, submitted, disputed, a ruled
    dispute not yet paid out (resolved), and the settling/resolving claims), its bid stakes held here, and the collateral held here for its bids on other registries; an order an
    organization posted (its treasury agent) is the organization's, never the fleet's;
  - contract escrow: an escrowed contract's total less its released milestones, while agreed, in progress or disputed;
  - voting locks: the staked field, labelled as such;
  - open A2A payment authorizations hold NOTHING (authorize moves no units: they stay liquid until settle), so they are shown beside the
    held total as `authorized_open`, never added to it.
The fleet's held figures leave out an organization's treasury agent (it is created under its owner's developer); LIQUID keeps counting its
balance, and says how much of it sits in those treasuries (`liquid_in_treasuries`, `treasuries` by organization: session-lead, work room
seq 1130). The existing fields keep their meaning; `total_with_held` is liquid plus held.

RED before: the summary had no held fields. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

A, B, C, T = ("did:theprotocol:hb:" + x for x in ("alpha", "bravo", "charlie", "treasury"))
X = "did:theprotocol:hb:xray"                 # another developer's agent
REMOTE_STAKES_DDL = (
    "CREATE TABLE guild_remote_stakes (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40) NOT NULL, host_registry VARCHAR(300) NOT NULL, "
    "bidder_did VARCHAR(120) NOT NULL, amount NUMERIC(30,10) NOT NULL, status VARCHAR(12) NOT NULL DEFAULT 'held', "
    "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), resolved_at TIMESTAMPTZ)")
NOW = None


def _now():
    return dt.datetime.now(dt.timezone.utc)


@pytest.fixture
async def mk():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text(REMOTE_STAKES_DDL))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner", is_verified=True))
        db.add(models.Developer(id=2, name="other", email="other@example.org", hashed_password="x", handle="other", is_verified=True))
        await db.flush()
        for did, dev, liquid, staked in ((A, 1, "1000", "5"), (B, 1, "500", "0"), (C, 1, "10", "0"), (T, 1, "300", "0"), (X, 2, "50", "0")):
            db.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x", creator_developer_id=dev,
                                status="active", liquid_balance=Decimal(liquid), staked_balance=Decimal(staked)))
        await db.commit()
        await db.execute(text("INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, treasury_agent_did, created_at, updated_at) "
                              "VALUES ('org-1', 'Firm A', 'firm-a', 1, true, '{}'::jsonb, :t, now(), now())"), {"t": T})
        await db.commit()
    yield maker
    await engine.dispose()


async def _sql(mk, sql, **p):
    async with mk() as db:
        await db.execute(text(sql), p)
        await db.commit()


async def _bond(mk, agent, amount, status, funded_by="self", funder=None):
    await _sql(mk, "INSERT INTO reputation_bonds (id, agent_did, amount, status, funded_by, funder_did, locked_at) "
                   "VALUES (:i, :a, :m, :s, :f, :d, now())", i=uuid.uuid4().hex, a=agent, m=Decimal(amount), s=status, f=funded_by, d=funder)


async def _buy(mk, agent, escrow, matched="0", refunded="0", side="buy", status="open"):
    async with mk() as db:
        lid = (await db.execute(text("SELECT id FROM exchange_listings LIMIT 1"))).scalar()
    if lid is None:
        lid = str(uuid.uuid4())
        async with mk() as db:
            db.add(models.ExchangeListing(id=lid, symbol="HBX", display_name="HB Shares", organization_id="org-1", treasury_agent_did=T, total_shares=1000, ipo_float=100, created_by_dev=1,
                                          ipo_price=Decimal("1"), status="active"))
            await db.commit()
    await _sql(mk, "INSERT INTO exchange_orders (id, listing_id, agent_did, side, order_type, price, qty, remaining, escrow_amount, "
                   "escrow_refunded, matched_notional, status, tif, post_only) VALUES (:i, :l, :a, :s, 'limit', 1, 10, 10, :e, :r, :m, :st, 'gtc', false)",
               i=str(uuid.uuid4()), l=lid, a=agent, s=side, e=Decimal(escrow), r=Decimal(refunded), m=Decimal(matched), st=status)


async def _order(mk, poster, bounty, status):
    oid = "gwo_" + uuid.uuid4().hex[:24]
    await _sql(mk, "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, created_at) "
                   "VALUES (:i, :p, 'job', :b, 'ECU', 0, :s, now())", i=oid, p=poster, b=Decimal(bounty), s=status)
    return oid


async def _contract(mk, client, total, status, released=(), pending=(), escrowed=True):
    cid = "ctr_" + uuid.uuid4().hex[:24]
    await _sql(mk, "INSERT INTO contracts (id, contract_type, origin_surface, client_did, title, currency, total_amount, fee_bps, status, "
                   "escrow_ref, created_at, updated_at) VALUES (:i, 'work_order', 'direct', :c, 'work', 'ECU', :t, 0, :s, :r, now(), now())",
               i=cid, c=client, t=Decimal(total), s=status, r=(f"ctrref:{cid}" if escrowed else None))
    seq = 0
    for amt, st in [(a, "released") for a in released] + [(a, "pending") for a in pending]:
        seq += 1
        await _sql(mk, "INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status) VALUES (:i, :c, :q, 'm', :a, :s)",
                   i="ctm_" + uuid.uuid4().hex[:24], c=cid, q=seq, a=Decimal(amt), s=st)


async def _auth(mk, caller, amount, status="authorized", minutes=15):
    await _sql(mk, "INSERT INTO a2a_payment_authorizations (id, caller_did, target_agent_did, amount, token_hash, token_prefix, status, "
                   "created_at, expires_at) VALUES (:i, :c, :t, :a, :h, 'apt_xx', :s, now(), now() + make_interval(mins => :m))",
               i=str(uuid.uuid4()), c=caller, t=X, a=Decimal(amount), h=uuid.uuid4().hex + uuid.uuid4().hex, s=status, m=minutes)


async def _summary(mk, dev=1):
    from agentvault_registry.routers.developers import get_teg_summary
    async with mk() as db:
        out = await get_teg_summary(db=db, current_developer=SimpleNamespace(id=dev))
    return out.model_dump() if hasattr(out, "model_dump") else dict(out)


async def _every_kind(mk):
    await _bond(mk, A, "250", "locked")                              # A's own bond
    await _bond(mk, B, "250", "matured")                             # matured, not reclaimed: still held
    await _bond(mk, X, "100", "locked", funded_by="wallet", funder=A)   # A funded another developer's agent: A's units
    await _bond(mk, C, "250", "locked", funded_by="treasury")        # the treasury's backstop: not the fleet's
    await _buy(mk, A, "100", matched="30")                           # 70 still held
    await _buy(mk, A, "100", matched="40", refunded="60", status="cancelled")   # refunded: nothing held
    await _buy(mk, A, "0", side="sell")
    await _order(mk, A, "40", "open")                                # A's own bounty
    await _order(mk, A, "50", "settled")                             # paid out: nothing held
    await _order(mk, T, "999", "open")                               # the organization's order: never the fleet's
    other = await _order(mk, X, "10", "open")
    await _sql(mk, "INSERT INTO guild_bids (order_id, bidder_did, price, eta_seconds, pitch, status, stake_amount, stake_status, created_at) "
                   "VALUES (:o, :b, 10, 60, 'p', 'open', 15, 'held', now())", o=other, b=B)          # B's stake on X's order
    await _sql(mk, "INSERT INTO guild_remote_stakes (id, order_id, host_registry, bidder_did, amount, status) "
                   "VALUES ('grs-1', 'gwo_far', 'https://far.example', :b, 7, 'held')", b=B)          # B's collateral for a far bid
    await _contract(mk, A, "200", "in_progress", released=("80",), pending=("120",))   # 120 still in escrow
    await _contract(mk, A, "300", "agreed", escrowed=False)          # the escrow never landed
    await _contract(mk, A, "90", "cancelled", pending=("90",))       # refunded on cancel
    await _auth(mk, A, "33")                                         # promised, still liquid
    await _auth(mk, A, "44", minutes=-5)                             # expired


async def test_every_kind_is_held_from_its_own_store_and_the_rest_is_not(mk):
    await _every_kind(mk)
    s = await _summary(mk)
    h = {k: Decimal(str(v)) for k, v in s["held"].items()}
    assert h == {"voting_locks": Decimal("5"), "bonds": Decimal("600"), "agora_buy_orders": Decimal("70"), "guild_escrow": Decimal("62"),
                 "contract_escrow": Decimal("120"), "total": Decimal("857")}
    assert Decimal(str(s["total_held_balance"])) == Decimal("857")
    assert Decimal(str(s["authorized_open"])) == Decimal("33")                    # shown beside, never added
    liquid = Decimal("1000") + Decimal("500") + Decimal("10") + Decimal("300")    # LIQUID keeps its meaning (every agent of the developer)
    assert Decimal(str(s["total_liquid_balance"])) == liquid
    assert Decimal(str(s["total_with_held"])) == liquid + Decimal("857")
    assert Decimal(str(s["total_staked_balance"])) == Decimal("5") and Decimal(str(s["total_balance"])) == liquid + Decimal("5")   # unchanged
    # LIQUID keeps its meaning and says how much of it sits in the organizations' treasuries the developer owns (not its agents' spending money)
    assert Decimal(str(s["liquid_in_treasuries"])) == Decimal("300")
    assert [(t["organization"], t["agent_did"], Decimal(str(t["liquid"]))) for t in s["treasuries"]] == [("Firm A", T, Decimal("300"))]


async def test_each_agent_s_held_units_are_its_own(mk):
    await _every_kind(mk)
    by = {did: {k: Decimal(str(v)) for k, v in kinds.items()} for did, kinds in (await _summary(mk))["held_by_agent"].items()}
    assert by[A] == {"voting_locks": Decimal("5"), "bonds": Decimal("350"), "agora_buy_orders": Decimal("70"), "guild_escrow": Decimal("40"),
                     "contract_escrow": Decimal("120"), "total": Decimal("585"), "authorized_open": Decimal("33")}
    assert by[B] == {"voting_locks": Decimal("0"), "bonds": Decimal("250"), "agora_buy_orders": Decimal("0"), "guild_escrow": Decimal("22"),
                     "contract_escrow": Decimal("0"), "total": Decimal("272"), "authorized_open": Decimal("0")}
    assert C not in by and T not in by and X not in by                           # nothing held, a treasury, another developer's


async def test_the_organization_s_treasury_holds_nothing_for_the_fleet(mk):
    await _sql(mk, "UPDATE agents SET staked_balance = 0")              # no voting lock either: the treasury's rows are the only ones
    await _bond(mk, T, "250", "locked")
    await _order(mk, T, "999", "open")
    await _buy(mk, T, "500")
    s = await _summary(mk)
    assert Decimal(str(s["held"]["total"])) == 0 and s["held_by_agent"] == {}
    assert s["held_excludes_treasuries"] == 1


async def test_a_fleet_with_nothing_held_reads_zero_and_another_developer_sees_only_its_own(mk):
    await _sql(mk, "UPDATE agents SET staked_balance = 0")
    s = await _summary(mk)
    assert {k: Decimal(str(v)) for k, v in s["held"].items()} == {k: Decimal(0) for k in
                                                                 ("voting_locks", "bonds", "agora_buy_orders", "guild_escrow", "contract_escrow", "total")}
    await _every_kind(mk)
    other = await _summary(mk, dev=2)
    assert Decimal(str(other["held"]["guild_escrow"])) == Decimal("10") and Decimal(str(other["held"]["bonds"])) == 0   # X's own bounty only
    assert list(other["held_by_agent"]) == [X]


async def test_released_forfeited_and_voided_bonds_hold_nothing(mk):
    for status in ("released", "forfeited", "voided"):
        await _bond(mk, f"did:theprotocol:hb:{status}", "250", status, funder=A, funded_by="wallet")
    assert Decimal(str((await _summary(mk))["held"]["bonds"])) == 0


@pytest.mark.parametrize("status,held", [("open", "40"), ("awarded", "40"), ("submitted", "40"), ("disputed", "40"), ("settling", "40"),
                                         ("resolved", "40"), ("resolving", "40"), ("settled", "0"), ("cancelled", "0")])
async def test_a_bounty_is_held_while_its_escrow_holds_it(mk, status, held):
    await _order(mk, A, "40", status)
    assert Decimal(str((await _summary(mk))["held"]["guild_escrow"])) == Decimal(held)
