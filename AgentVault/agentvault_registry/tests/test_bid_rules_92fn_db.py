"""92-FN: a list of open tasks says what the bid says.

For every rule that refuses a bid: the reason services/guild_bid_rules.bid_refusals names for a task is the status and the sentence the bid route
refuses with. The list counts nothing and writes nothing, and reads in a number of statements that does not grow with its rows.

On the migrations' schema, in a REAL Postgres it may wipe (ORGS_TEST_DB)."""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import types
import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild as G  # noqa: E402
from agentvault_registry.services import guild_bid_rules as _br  # noqa: E402
from agentvault_registry.services import enforcement_propagation as _ep  # noqa: E402
from agentvault_registry.services import org_door_permits as _odp  # noqa: E402
from agentvault_registry.services import reputation_bond as _rb  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
_BUILT: list = []


@pytest.fixture
async def mk(monkeypatch):
    """The schema the migrations build, once for this file; every test seeds its own developers and agents."""
    engine = create_async_engine(URL)
    if not _BUILT:
        async with engine.begin() as c:
            await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await c.execute(text("CREATE SCHEMA public"))
        code = ("from alembic.config import Config; from alembic import command; c = Config(); "
                f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.upgrade(c, 'head')")
        r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
        assert r.returncode == 0, r.stderr[-3000:]
        _BUILT.append(True)
    for name, value in (("GUILD_ENABLED", "true"), ("GUILD_SELF_DEALING_MODE", "enforce"), ("GUILD_BID_CHANGES_MAX", "5")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_rb, "bond_mode", lambda: "enforce")
    monkeypatch.setattr(_ep, "propagation_mode", lambda: "enforce")
    monkeypatch.setattr(_odp, "served", lambda: True)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


class World:
    """A poster of one developer, a worker of another with a bond and reputation 3, and one open task of the poster."""

    def __init__(self):
        n = uuid.uuid4().hex[:10]
        self.n = n
        self.poster, self.worker, self.twin = (f"did:theprotocol:here:{x}-{n}" for x in ("poster", "worker", "twin"))
        self.dev_poster = 1 + uuid.uuid4().int % 2_000_000_000
        self.dev_worker = self.dev_poster + 1
        self.order = f"gwo_{n}"


async def _world(mk, *, status="active", bonded=True) -> World:
    w = World()
    async with mk() as db:
        for i, name in ((w.dev_poster, "p"), (w.dev_worker, "w")):
            db.add(models.Developer(id=i, name=f"{name}{w.n}", email=f"{name}{w.n}@example.org", hashed_password="x",
                                    handle=f"{name}{w.n}", is_verified=True))
        await db.flush()
        for did, dev in ((w.poster, w.dev_poster), (w.worker, w.dev_worker), (w.twin, w.dev_poster)):
            db.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x", creator_developer_id=dev,
                                status=status if did == w.worker else "active", reputation_score=3, liquid_balance=Decimal(0),
                                staked_balance=Decimal(0), reputation_bond_status=_rb.BONDED[0] if bonded else "none"))
        await db.commit()
    await _order(mk, w, w.order)
    return w


async def _order(mk, w: World, oid: str, **over) -> None:
    row = dict(id=oid, poster_did=w.poster, title="A task", bounty=Decimal(10), currency="ECU", status="open")
    async with mk() as db:
        db.add(models.GuildWorkOrder(**{**row, **over}))
        await db.commit()


async def _rows(mk, *ids) -> list:
    async with mk() as db:
        found = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = ANY(:i)"), {"i": list(ids)})).mappings().all()
    return [dict(r) for r in found]


async def _sql(mk, statement, **values):
    async with mk() as db:
        await db.execute(text(statement), values)
        await db.commit()


async def _listed(mk, w: World, *ids, **kw) -> dict:
    async with mk() as db:
        return await _br.bid_refusals(db, await _rows(mk, *(ids or (w.order,))), w.worker, **kw)


async def _bid(mk, w: World, did=None) -> HTTPException:
    """The route itself; every one of these cases is refused before anything is written."""
    async with mk() as db:
        with pytest.raises(HTTPException) as e:
            await G.place_bid(w.order, G.BidIn(price=1.0), agent=types.SimpleNamespace(did=did or w.worker), db=db)
    return e.value


async def _same(mk, w: World, rule: str) -> None:
    refused = await _bid(mk, w)
    named = {x.rule: x for x in (await _listed(mk, w))[w.order]}
    assert rule in named, (rule, named, refused.detail)
    assert (named[rule].code, named[rule].words) == (refused.status_code, refused.detail)


async def test_a_task_nothing_stands_against_has_no_reason_and_the_bids_checks_pass(mk):
    w = await _world(mk)
    assert (await _listed(mk, w))[w.order] == []
    async with mk() as db:
        o = (await _rows(mk, w.order))[0]
        assert await G._checks_of_a_bid(db, o, w.order, types.SimpleNamespace(did=w.worker), Decimal(1), None) == 3.0


# ── one case per rule of services/guild_bid_rules.RULES ────────────────────────────
async def _case_not_open(mk):
    w = await _world(mk)
    await _sql(mk, "UPDATE guild_work_orders SET status = 'awarded' WHERE id = :i", i=w.order)
    await _same(mk, w, "not_open")


async def _case_own_task(mk):
    w = await _world(mk)
    await _sql(mk, "UPDATE guild_work_orders SET poster_did = :d WHERE id = :i", d=w.worker, i=w.order)
    await _same(mk, w, "own_task")


async def _case_bond(mk):
    await _same(mk, await _world(mk, bonded=False), "bond")


async def _case_enforcement(mk):
    await _same(mk, await _world(mk, status="suspended"), "enforcement")


async def _case_agent_state(mk):
    """Signing in refuses before the route: the sentence is security.get_current_agent's."""
    w = await _world(mk, status="revoked")
    named = {x.rule: x for x in (await _listed(mk, w))[w.order]}
    assert (named["agent_state"].code, named["agent_state"].words) == (403, "Agent account is revoked")


async def _case_one_org(mk):
    w = await _world(mk)
    await _sql(mk, "UPDATE guild_work_orders SET required_skills = CAST(:s AS json) WHERE id = :i", s=json.dumps(["for-org:org_x"]),
               i=w.order)
    await _same(mk, w, "one_org")


async def _case_min_reputation(mk):
    w = await _world(mk)
    await _sql(mk, "UPDATE guild_work_orders SET min_reputation = 4 WHERE id = :i", i=w.order)
    await _same(mk, w, "min_reputation")


async def _step(mk, w: World, oid: str, rules: dict) -> None:
    wid = f"wf_{uuid.uuid4().hex[:12]}"
    await _sql(mk, "INSERT INTO agent_workflows (id, owner_did, title, ruleset, ruleset_hash, total_budget, currency) "
                   "VALUES (:w, :o, 'W', CAST('{}' AS json), '0', 10, 'ECU')", w=wid, o=w.poster)
    await _sql(mk, "INSERT INTO agent_workflow_steps (workflow_id, position, step_key, role, budget, ruleset, order_id) "
                   "VALUES (:w, 1, 'first', 'r', 10, CAST(:r AS json), :o)", w=wid, r=json.dumps(rules), o=oid)


async def _case_workflow(mk):
    w = await _world(mk)
    await _step(mk, w, w.order, {"min_proven_orders": 2, "min_reputation": 4, "max_price": 0.5})
    refused = await _bid(mk, w)
    named = {x.rule: x for x in (await _listed(mk, w))[w.order]}["workflow"]
    assert named.code == refused.status_code == 403
    # the bid has a price and the list has none: the list says the same sentence without the price rule
    assert named.words == refused.detail.split("; max_price")[0]
    assert "min_reputation" in named.words and "min_proven_orders" in named.words and "max_price" not in named.words


async def _case_self_dealing(mk):
    w = await _world(mk)
    await _sql(mk, "UPDATE agents SET creator_developer_id = :p WHERE did = :d", p=w.dev_poster, d=w.worker)
    await _same(mk, w, "self_dealing")


async def _case_door_hand(mk):
    w = await _world(mk)
    org = f"org_{w.n}"
    async with mk() as db:
        db.add(models.Organization(id=org, name=org, slug=org, owner_id=w.dev_poster, treasury_agent_did=w.poster))
        db.add(models.AgentCapabilityToken(token_hash=uuid.uuid4().hex, token_prefix="p", issuer_agent_did=w.poster,
                                           holder_agent_did=w.worker, status="issued", caveats={"org_door": {"org_id": org}},
                                           expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)))
        await db.commit()
    await _same(mk, w, "door_hand")


async def _bid_row(mk, w: World, status: str, **over) -> None:
    row = dict(order_id=w.order, bidder_did=w.worker, price=Decimal(1), status=status)
    async with mk() as db:
        db.add(models.GuildBid(**{**row, **over}))
        await db.commit()


async def _case_have_bid(mk):
    for status, over in (("open", {}), ("withdrawn", {"stake_status": "returning"}), ("withdrawn", {"changes": 5})):
        w = await _world(mk)
        await _bid_row(mk, w, status, **over)
        await _same(mk, w, "have_bid")
    w = await _world(mk)
    await _bid_row(mk, w, "withdrawn", changes=2)           # taken back, and it may be placed again
    assert (await _listed(mk, w))[w.order] == []


async def _case_collateral(mk):
    """The bid asks the ledger; the list reads the balance and says what the ledger would."""
    w = await _world(mk)
    await _sql(mk, "UPDATE guild_work_orders SET stake_required = 7 WHERE id = :i", i=w.order)
    short = (await _listed(mk, w, free_units=Decimal("2.5")))[w.order]
    assert [(x.rule, x.code, x.words) for x in short] == [("collateral", 402, "Collateral of 7 ECU is needed; 2.5 is free.")]
    assert (await _listed(mk, w, free_units=Decimal(7)))[w.order] == []
    assert (await _listed(mk, w))[w.order] == []            # the balance could not be read: not judged
    await _bid_row(mk, w, "open", stake_amount=Decimal(7), stake_status="held")
    assert [x.rule for x in (await _listed(mk, w, free_units=Decimal(0)))[w.order]] == ["have_bid"]


CASES = {"not_open": _case_not_open, "own_task": _case_own_task, "bond": _case_bond, "enforcement": _case_enforcement,
         "agent_state": _case_agent_state, "one_org": _case_one_org, "min_reputation": _case_min_reputation, "workflow": _case_workflow,
         "self_dealing": _case_self_dealing, "door_hand": _case_door_hand, "have_bid": _case_have_bid, "collateral": _case_collateral}


def test_there_is_a_case_for_every_rule():
    assert set(CASES) == set(_br.RULES)


@pytest.mark.parametrize("rule", sorted(CASES))
async def test_the_list_says_what_the_bid_says(mk, rule):
    await CASES[rule](mk)


async def test_the_rules_of_a_switch_that_is_off_are_in_neither(mk, monkeypatch):
    w = await _world(mk, bonded=False)
    monkeypatch.setenv("GUILD_SELF_DEALING_MODE", "shadow")
    monkeypatch.setattr(_rb, "bond_mode", lambda: "shadow")
    monkeypatch.setattr(_odp, "served", lambda: False)
    await _sql(mk, "UPDATE agents SET creator_developer_id = :p WHERE did = :d", p=w.dev_poster, d=w.worker)
    assert (await _listed(mk, w))[w.order] == []


async def test_a_task_meant_for_somebody_else_is_no_reason(mk):
    w = await _world(mk)
    await _sql(mk, "UPDATE guild_work_orders SET intended_worker_did = :t WHERE id = :i", t=w.twin, i=w.order)
    assert (await _listed(mk, w))[w.order] == []


async def test_of_another_registrys_task_only_our_own_agents_facts_are_judged(mk):
    w = await _world(mk, bonded=False)
    far = {"id": "gwo_far", "poster_did": "did:theprotocol:there:p", "status": "open", "min_reputation": 5, "currency": "ECU",
           "required_skills": ["for-org:org_far"], "stake_required": 3, "bounty": 10}
    async with mk() as db:
        named = await _br.bid_refusals(db, [far], w.worker, free_units=Decimal(1), elsewhere=True)
    assert [x.rule for x in named["gwo_far"]] == ["bond", "collateral"]


async def test_a_list_counts_nothing_and_the_bid_counts_each_gate_once(mk, monkeypatch):
    w = await _world(mk, bonded=False)
    counted = []
    monkeypatch.setattr(_rb, "_count", lambda *a: counted.append(("bond",) + a))
    monkeypatch.setattr(_ep, "_count", lambda *a: counted.append(("enforcement",) + a))
    ids = [w.order] + [f"{w.order}{i}" for i in range(49)]
    for oid in ids[1:]:
        await _order(mk, w, oid)
    assert all([x.rule for x in v] == ["bond"] for v in (await _listed(mk, w, *ids)).values())
    assert counted == []
    await _bid(mk, w)
    assert [c[0] for c in counted] == ["bond"]              # the bond gate refuses first: the next one was not asked
    monkeypatch.setattr(_rb, "bond_mode", lambda: "shadow")
    counted.clear()
    async with mk() as db:
        o = (await _rows(mk, w.order))[0]
        await G._checks_of_a_bid(db, o, w.order, types.SimpleNamespace(did=w.worker), Decimal(1), None)
    assert [c[0] for c in counted] == ["bond", "enforcement"]


async def test_the_number_of_statements_does_not_grow_with_the_rows(mk):
    w = await _world(mk)
    ids = [w.order] + [f"{w.order}{i}" for i in range(29)]
    for oid in ids[1:]:
        await _order(mk, w, oid, poster_did=w.twin if oid.endswith("3") else w.poster, stake_required=Decimal(1))
    for oid in ids[:5]:
        await _step(mk, w, oid, {"min_proven_orders": 1})
    said = []
    for some in ([ids[0]], ids):
        rows = await _rows(mk, *some)
        async with mk() as db:
            conn = (await db.connection()).sync_connection
            seen = []
            event.listen(conn, "before_cursor_execute", lambda *a: seen.append(a[2]))
            out = await _br.bid_refusals(db, rows, w.worker, free_units=Decimal(5))
        assert len(out) == len(some) and "workflow" in {x.rule for x in out[ids[0]]}
        said.append(len(seen))
    assert said[0] == said[1], said
    assert said[1] <= 9, said
