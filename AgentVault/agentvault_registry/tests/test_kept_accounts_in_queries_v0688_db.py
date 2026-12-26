"""V0688 88-LN: three queries that took "the person's agents" took the registry's own accounts with them, on a REAL Postgres.

  * the slash cascade orders a developer's other agents by what each holds, so an organization's treasury the person made, with the most in it,
    came first and was asked to give, and (limited to a few) crowded real agents out of the list;
  * the purchase by e-mail credits the person's first active agent, which could be a treasury they made (units only come in, but not into
    the organization's account by an address);
  * the clause that leaves such rows out (identifiers.not_a_kept_account) is the rule of `is_kept_account` written for a query: both are run here
    over every kind of name a request can carry, and they must agree.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import identifiers, models  # noqa: E402
from agentvault_registry.routers import fiat_onramp  # noqa: E402
from agentvault_registry.services import slash_order  # noqa: E402
from tests._agent_names import KEPT_HERE, NAMES, some  # noqa: E402


@pytest.fixture
async def w():
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        dev = models.Developer(name="maker", email="maker@example.org", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        seen = SimpleNamespace(s=s, dev=dev, n=0)
        yield seen
    await engine.dispose()


async def add(w, did, **kw):
    w.n += 1
    row = models.Agent(did=did, client_id=f"c{w.n}", hashed_client_secret="h", creator_developer_id=w.dev.id, status="active", **kw)
    w.s.add(row)
    await w.s.flush()
    return row


async def test_the_clause_and_the_rule_agree_over_every_kind_of_name(w):
    names = {}
    for kind, make in NAMES.items():
        names[make()] = kind
    for did in names:
        await add(w, did)
    left = {r[0] for r in (await w.s.execute(select(models.Agent.did).where(identifiers.not_a_kept_account(models.Agent.did)))).all()}
    assert left == {d for d in names if not identifiers.is_kept_account(d)}, {k: v for d, v in names.items() if (d in left) == identifiers.is_kept_account(d)}
    assert {names[d] for d in names if d not in left} >= {"an organization's treasury", "a listing's treasury", "an exchange's gateway",
                                                          "a developer's wallet", "an escrow account", "a word of the ledger"}


async def test_the_slash_cascade_never_reaches_a_kept_account_and_it_cannot_crowd_a_real_agent_out(w, monkeypatch):
    defendant = await add(w, some())
    real = await add(w, some(), liquid_balance=Decimal("5"))
    for kind in KEPT_HERE:
        await add(w, NAMES[kind](), liquid_balance=Decimal("1000000"))                     # holds the most: first in the cascade's order
    await w.s.commit()
    monkeypatch.setattr(slash_order, "CASCADE_MAX_AGENTS", 1)
    refusal, rows = await slash_order.cascade_agents(w.s, defendant)
    assert [a.did for a in rows] == [real.did], refusal


async def test_a_purchase_by_e_mail_credits_an_agent_of_the_person_not_a_treasury_they_made(w):
    await add(w, NAMES["an organization's treasury"]())                                       # the lowest id: the first an unordered read finds
    await add(w, NAMES["a listing's treasury"]())
    mine = await add(w, some())
    await w.s.commit()
    did, dev_id = await fiat_onramp._resolve_or_create_anonymous(db=w.s, email="maker@example.org", purchase=None)
    assert (did, dev_id) == (mine.did, w.dev.id)
