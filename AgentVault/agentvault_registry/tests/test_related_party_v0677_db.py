"""V0677 77-R1 (order gwo_23911e4fa4771b21685bab5a): the related-party rule on a REAL PostgreSQL, the past computed from the books.

  - Migration 0262's backfill (the SQL twin of related_party.relate) and the Python rule give the same answer and the same reason for every
    order and contract of a table that reaches each of the rule's reasons, on a schema the migrations built.
  - The award and the accept recorders write the rule's answer and its basis.
  - The real award() on asyncpg (V0666's harness, tests/test_guild_award_asyncpg_v0666.py) records the relation of the order it awards.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (and FIRMS_TEST_DB another, for the award). Red before: no column, no rule.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import pathlib
import subprocess
import sys

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import related_party as rp  # noqa: E402

if os.environ.get("FIRMS_TEST_DB"):   # V0666's award harness: its fixtures `db` and `quiet` (its module skips without FIRMS_TEST_DB)
    from tests.test_guild_award_asyncpg_v0666 import db, quiet  # noqa: E402,F401

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)


def _migration():
    spec = importlib.util.spec_from_file_location("m0262", ALEMBIC / "versions" / "0262_party_relation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _upgrade():
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.upgrade(c, 'head')")
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


def _dev(i):
    return models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True)


def _agent(did, dev, org=None):
    return models.Agent(did=did, client_id=f"c-{did[-8:]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                        created_at=THEN, organization_id=org)


def _org(oid, owner, treasury=None):
    return models.Organization(id=oid, name=oid, slug=oid, owner_id=owner, treasury_agent_did=treasury, created_at=THEN, updated_at=THEN)


def _order(oid, poster, worker, *, payee=None, payee_org=None, p_org=None, w_org=None):
    return models.GuildWorkOrder(id=oid, poster_did=poster, worker_did=worker, payee_did=payee, payee_org_id=payee_org,
                                 poster_org_at_award=p_org, worker_org_at_award=w_org, title=oid, bounty=5, currency="ECU",
                                 status="awarded", created_at=THEN)


def _contract(cid, client, provider, *, payee=None, payee_org=None):
    return models.Contract(id=cid, client_did=client, provider_did=provider, payee_did=payee, payee_org_id=payee_org, title=cid,
                           currency="ECU", total_amount=5, status="agreed", created_at=THEN)


ORDERS = {   # order id -> the reason the rule must give
    "gwo_r01": "same_developer:worker",
    "gwo_r02": "same_developer:payee",
    "gwo_r03": "same_developer:payee_org_owner",
    "gwo_r04": "same_organization:org_at_award",
    "gwo_r05": "same_organization:treasury_hires_its_member",
    "gwo_r06": "same_organization:treasury_pays_its_org",
    "gwo_r07": "same_organization:pays_the_posters_org",
    "gwo_r08": "not_stated:poster_owner_unknown",
    "gwo_r09": "not_stated:worker_homed_elsewhere",
    "gwo_r10": "not_stated:payee_homed_elsewhere",
    "gwo_r11": "unrelated:owners_differ",
}
CONTRACTS = {"ctr_r01": "same_developer:worker", "ctr_r02": "same_organization:org_at_award", "ctr_r03": "unrelated:owners_differ",
             "ctr_r04": "not_stated:worker_homed_elsewhere"}


@pytest.fixture
async def mig():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    _upgrade()
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3, 4):
            s.add(_dev(i))
        await s.flush()
        members = {"did:a:colleague": "org-a", "did:a:stranger": "org-z", "did:a:member-a": "org-a", "did:a:poster-p": "org-p"}
        for did, dev in (("did:a:poster", 1), ("did:a:mine", 1), ("did:a:colleague", 2), ("did:a:stranger", 3), ("did:a:treasury-a", 2),
                         ("did:a:member-a", 4), ("did:a:poster-p", 1)):
            s.add(_agent(did, dev))                              # organizations name their treasury agents, so agents come first
        await s.flush()
        # org-a's owner is not its treasury agent's developer, or the treasury paying it reads same_developer:payee_org_owner first
        for o in (_org("org-a", 3, "did:a:treasury-a"), _org("org-z", 3), _org("org-mine", 1), _org("org-p", 3)):
            s.add(o)
        await s.flush()
        for did, org in members.items():
            await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = :d"), {"o": org, "d": did})
        for o in (_order("gwo_r01", "did:a:poster", "did:a:mine"),
                  _order("gwo_r02", "did:a:poster", "did:a:stranger", payee="did:a:mine"),
                  _order("gwo_r03", "did:a:poster", "did:a:stranger", payee_org="org-mine"),
                  _order("gwo_r04", "did:a:poster", "did:a:colleague", p_org="org-a", w_org="org-a"),
                  _order("gwo_r05", "did:a:treasury-a", "did:a:member-a", w_org="org-a"),
                  _order("gwo_r06", "did:a:treasury-a", "did:a:stranger", payee_org="org-a", w_org="org-z"),
                  _order("gwo_r07", "did:a:poster-p", "did:a:stranger", payee_org="org-p", p_org="org-p", w_org="org-z"),
                  _order("gwo_r08", "did:b:poster-elsewhere", "did:a:stranger"),
                  _order("gwo_r09", "did:a:poster", "did:b:worker-elsewhere"),
                  _order("gwo_r10", "did:a:poster", "did:a:stranger", payee="did:b:payee-elsewhere"),
                  _order("gwo_r11", "did:a:poster", "did:a:stranger", w_org="org-z")):
            s.add(o)
        for c in (_contract("ctr_r01", "did:a:poster", "did:a:mine"), _contract("ctr_r02", "did:a:colleague", "did:a:member-a"),
                  _contract("ctr_r03", "did:a:poster", "did:a:stranger"), _contract("ctr_r04", "did:a:poster", "did:b:worker-elsewhere")):
            s.add(c)
        await s.commit()
    yield mk
    await engine.dispose()


async def _stored(mk, table, ids):
    async with mk() as s:
        rows = (await s.execute(text(f"SELECT id, party_relation, party_relation_basis FROM {table} WHERE id = ANY(:i)"), {"i": list(ids)})).all()
    return {r[0]: (r[1], (r[2] or {}).get("because"), r[2]) for r in rows}


async def test_the_backfill_and_the_rule_give_the_same_answer_for_every_reason(mig):
    m = _migration()
    async with mig() as s:
        await s.execute(text(m.backfill_sql("guild_work_orders", m.ORDER_FACTS)))
        await s.execute(text(m.backfill_sql("contracts", m.CONTRACT_FACTS)))
        await s.commit()
    orders, contracts = await _stored(mig, "guild_work_orders", ORDERS), await _stored(mig, "contracts", CONTRACTS)
    async with mig() as s:
        for oid, want in ORDERS.items():
            row = (await s.execute(text("SELECT * FROM guild_work_orders WHERE id = :o"), {"o": oid})).mappings().one()
            rel = await rp.of_order(s, dict(row))
            assert rel.because == want, (oid, rel.because)
            assert orders[oid][:2] == (rel.answer, rel.because), (oid, orders[oid], rel.because)
            assert orders[oid][2]["computed"] == "backfill_0262"
        for cid, want in CONTRACTS.items():
            row = (await s.execute(text("SELECT * FROM contracts WHERE id = :c"), {"c": cid})).mappings().one()
            rel = await rp.of_contract(s, dict(row))
            assert rel.because == want and contracts[cid][:2] == (rel.answer, rel.because), (cid, contracts[cid], rel.because)


async def test_the_recorders_write_the_rules_answer_and_basis(mig):
    async with mig() as s:
        assert (await rp.record_on_order(s, "gwo_r04")).because == "same_organization:org_at_award"
        assert (await rp.record_on_contract(s, "ctr_r03")).because == "unrelated:owners_differ"
        await s.commit()
    o = (await _stored(mig, "guild_work_orders", ["gwo_r04"]))["gwo_r04"]
    c = (await _stored(mig, "contracts", ["ctr_r03"]))["ctr_r03"]
    assert o[0] == "same_organization" and o[2]["poster_did"] == "did:a:poster" and o[2]["worker_org"] == "org-a"
    assert c[0] == "unrelated" and c[2]["rule"] == "related_party/1" and "computed" not in c[2]


@pytest.mark.skipif(not os.environ.get("FIRMS_TEST_DB"), reason="the award runs on FIRMS_TEST_DB (V0666's harness)")
async def test_the_real_award_records_the_orders_relation(db, quiet):
    G = quiet
    bid_id = (await db.execute(text("SELECT id FROM guild_bids WHERE order_id='gwo_award0001'"))).scalar()
    poster = await db.get(models.Agent, (await db.execute(text("SELECT id FROM agents WHERE did='did:a:poster'"))).scalar())
    await G.award("gwo_award0001", G.AwardIn(bid_id=bid_id), poster, db)
    row = (await db.execute(text("SELECT party_relation, party_relation_basis FROM guild_work_orders WHERE id='gwo_award0001'"))).one()
    assert row[0] == "unrelated" and row[1]["because"] == "unrelated:owners_differ" and row[1]["worker_org"] == "org-w", row
