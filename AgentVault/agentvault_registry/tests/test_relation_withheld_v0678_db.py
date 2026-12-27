"""V0678 78-CF (after 77-R2's finding 7): an order's and a contract's related-party answer is read by their parties and an admin only.

Found reading the trial cut (78-CF, work room 2801): GET /api/v1/guild/orders/{oid} is public and, since 77-R1, its row carried
`party_relation` and `party_relation_basis` to anyone; a developer's sign-in read every contract's the same way. `same_organization`
names an affiliation this registry states in public only while the organization is listed and the agent shows it (services/org_mark.py).
The rule now (services/related_party.withhold, one rule): the parties and an admin read both members, as they read a deliverable; anyone
else reads both null and `party_relation_withheld` true. The federation read of an order names neither, and guildGetOrder reads the
order read's own route.

Through the routes' own functions on real rows: the order read (routers/guild.order_detail), the federation read
(federated_order_detail) and the contract read (routers/contracts_v2.get_contract_v2).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import pathlib
import types
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

BASIS = '{"rule": "related_party/1", "because": "same_organization", "worker_owner_known": true, "poster_owner_known": true}'
MEMBERS = ("party_relation", "party_relation_basis")


# the table a migration creates (0118_guild_travel_credentials); it has no ORM model, so create_all leaves it out
TRAVEL_DDL = """
    CREATE TABLE IF NOT EXISTS guild_travel_credentials (
        id            VARCHAR(40) PRIMARY KEY,
        order_id      VARCHAR(40) NOT NULL,
        host_registry VARCHAR(300) NOT NULL,
        worker_did    VARCHAR(120) NOT NULL,
        poster_did    VARCHAR(120) NOT NULL,
        stars         INTEGER,
        bounty        NUMERIC(30, 10),
        currency      VARCHAR(12),
        bundle        JSONB NOT NULL,
        pubkey_id     VARCHAR(32),
        verified      BOOLEAN NOT NULL DEFAULT FALSE,
        received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uix_gtc_host_order UNIQUE (host_registry, order_id)
    )
"""


@pytest.fixture
async def maker(monkeypatch):
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("CONTRACTS_V2_ENABLED", "true")
    monkeypatch.delenv("REQUIRE_ADMIN_2FA", raising=False)
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text(TRAVEL_DDL))      # the record of a side on a contract reads it
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seed(maker):
    """An organization (owner: developer `owner`) whose treasury posted an order its own agent works on: same_organization, and its
    contract mirror. `stranger` is another developer with an agent of its own; `admin` is an admin of this registry."""
    from agentvault_registry.models import Agent, Developer, Organization, OrganizationMember
    ns = types.SimpleNamespace()
    async with maker() as s:
        devs = {}
        for name, admin in (("owner", False), ("stranger", False), ("admin", True)):
            d = Developer(name=f"{name}-{uuid.uuid4().hex[:6]}", email=f"{name}{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True, is_admin=admin)
            s.add(d)
            devs[name] = d
        await s.flush()
        ns.devs = devs
        ns.treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        ns.worker = f"did:theprotocol:home.test:worker-{uuid.uuid4()}"
        ns.stranger_agent = f"did:theprotocol:home.test:stranger-{uuid.uuid4()}"
        for did, dev in ((ns.treasury, devs["owner"]), (ns.worker, devs["owner"]), (ns.stranger_agent, devs["stranger"])):
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id,
                        status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Org", slug=f"org-{uuid.uuid4().hex[:6]}", owner_id=devs["owner"].id,
                           is_active=True, settings={}, treasury_agent_did=ns.treasury)
        s.add(org)
        await s.flush()
        s.add(OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=devs["owner"].id, role="owner",
                                 is_active=True))
        await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = :d"), {"o": org.id, "d": ns.worker})
        await s.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, worker_did, party_relation, "
            "party_relation_basis) VALUES ('gwo_rel', :p, 't', 10, 'ECU', 250, 'awarded', :w, 'same_organization', CAST(:b AS JSONB))"),
            {"p": ns.treasury, "w": ns.worker, "b": BASIS})
        from agentvault_registry.models import Contract
        s.add(Contract(id="ctr_rel", client_did=ns.treasury, provider_did=ns.worker, title="t", currency="ECU", total_amount=10,
                       status="accepted"))
        await s.flush()
        await s.execute(text("UPDATE contracts SET party_relation = 'same_organization', party_relation_basis = CAST(:b AS JSONB) "
                             "WHERE id = 'ctr_rel'"), {"b": BASIS})
        await s.commit()
    return ns


async def _order(maker, dev=None, agent_did=None):
    from agentvault_registry.routers import guild
    async with maker() as s:
        reader = {"kind": "agent", "agent_did": agent_did} if agent_did else None
        out = await guild.order_detail("gwo_rel", db=s, dev=dev, reader=reader)
    return out["order"] if isinstance(out, dict) and "order" in out else out


async def _contract(maker, actor):
    from agentvault_registry.routers import contracts_v2
    async with maker() as s:
        return await contracts_v2.get_contract_v2("ctr_rel", request=None, actor=actor, db=s)


def _withheld(row):
    return all(row.get(k) is None for k in MEMBERS) and row.get("party_relation_withheld") is True


def _stated(row):
    return row.get("party_relation") == "same_organization" and (row.get("party_relation_basis") or {}).get("because") == \
        "same_organization" and not row.get("party_relation_withheld")


async def test_an_anonymous_read_of_the_order_states_neither_member(maker):
    await _seed(maker)
    assert _withheld(await _order(maker))


async def test_another_signed_in_developer_and_a_stranger_agent_read_neither(maker):
    ns = await _seed(maker)
    assert _withheld(await _order(maker, dev=ns.devs["stranger"]))
    assert _withheld(await _order(maker, agent_did=ns.stranger_agent))


async def test_the_parties_and_an_admin_still_read_both(maker):
    ns = await _seed(maker)
    assert _stated(await _order(maker, agent_did=ns.worker)), "the worker"
    assert _stated(await _order(maker, agent_did=ns.treasury)), "the poster (the organization's treasury)"
    assert _stated(await _order(maker, dev=ns.devs["owner"])), "the developer behind the parties, the organization's owner"
    assert _stated(await _order(maker, dev=ns.devs["admin"])), "an admin"


async def test_the_federation_read_names_neither(maker):
    from agentvault_registry.routers import guild
    await _seed(maker)
    async with maker() as s:
        out = await guild.federated_order_detail("gwo_rel", db=s, peer_spiffe_id="spiffe://peer.test/registry")
    assert not set(MEMBERS) & set(out) and out["id"] == "gwo_rel"


async def test_a_contract_read_states_the_answer_to_its_parties_and_an_admin_only(maker):
    ns = await _seed(maker)
    with pytest.raises(HTTPException) as other:   # V0689 89-CS: a developer who answers for neither side reads none of the contract
        await _contract(maker, {"kind": "developer", "developer": ns.devs["stranger"]})
    assert other.value.status_code == 403
    assert _stated(await _contract(maker, {"kind": "developer", "developer": ns.devs["owner"]}))
    assert _stated(await _contract(maker, {"kind": "developer", "developer": ns.devs["admin"]}))
    assert _stated(await _contract(maker, {"kind": "agent", "agent_did": ns.worker}))
    with pytest.raises(HTTPException) as e:   # as before: an agent no party to a concluded contract reads none of it
        await _contract(maker, {"kind": "agent", "agent_did": ns.stranger_agent})
    assert e.value.status_code == 403


def test_guild_get_order_reads_the_order_reads_own_route():
    src = (pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "mcp" / "tools_guild.py").read_text()
    assert '_guild_get(f"/api/v1/guild/orders/{seg(order_id)}"' in src, "the tool reads the route this file holds to the rule"
