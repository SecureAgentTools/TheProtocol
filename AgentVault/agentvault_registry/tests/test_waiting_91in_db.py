"""91-IN (DESIGN_91IN sections 2 and 6): the one list of what waits for a person, on a REAL PostgreSQL.

A person with three agents and two organizations, a stranger with the same, a plain member of one of them and an account that may treat
the treasury's queue. Each kind stands once, the stranger sees none of it, a plain member sees no treasury row; a kind that cannot be read
is named and counted out; the hour that moves a row to "now"; more than fifty of one kind; words and links of a delivery only; only
agents that can act; a copy held elsewhere is an offer or work; a hand-in is a row only while the payer's yes would be taken.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no module waiting, no route.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import guild  # noqa: E402
from agentvault_registry.routers import waiting as routes  # noqa: E402
from agentvault_registry.security import get_current_developer  # noqa: E402
from agentvault_registry.services import waiting as svc  # noqa: E402
from agentvault_registry.services.contract_views import AGREED, CHECKED, checked_mark  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
ME, STRANGER, MEMBER, OTHER, ADMIN = 1, 2, 3, 4, 5
TABLES = ("developers", "agents", "agent_cards", "work_steps", "organizations", "organization_members", "guild_work_orders", "guild_order_events",
          "guild_bids", "contracts", "contract_milestones", "contract_replicas", "chat_approvals", "chat_approval_amendments",
          "conversations", "agent_spend_approvals", "liability_challenges", "disputes", "funding_requests", "governance_proposals",
          "votes", "attestations", "agent_workflows", "agent_workflow_steps", "organization_agent_requests", "code_changes", "contract_events",
          "a2a_payment_authorizations")
_MIGRATED = False


def _there() -> bool:
    """Whether the migrated tables stand: another file on the same database may have dropped the schema, or built it from the
    models, since this process migrated it."""
    async def look():
        engine = create_async_engine(URL)
        try:
            async with engine.connect() as c:
                return (await c.execute(text("SELECT count(*) FROM unnest(CAST(:names AS text[])) AS t(name) "
                                             "WHERE to_regclass('public.' || name) IS NULL"),
                                        {"names": ["alembic_version", *TABLES]})).scalar() == 0
        finally:
            await engine.dispose()
    with ThreadPoolExecutor(max_workers=1) as one:           # the fixture that asks runs inside an event loop already
        return one.submit(asyncio.run, look()).result()


def _migrate_once():
    global _MIGRATED
    if _MIGRATED and _there():
        return
    code = textwrap.dedent(f"""
        import asyncio
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        async def wipe():
            e = create_async_engine({URL!r})
            async with e.begin() as c:
                await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await c.execute(text("CREATE SCHEMA public"))
            await e.dispose()
        asyncio.run(wipe())
        from alembic.config import Config
        from alembic import command
        c = Config()
        c.set_main_option("script_location", {str(ALEMBIC)!r})
        command.upgrade(c, "head")
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    _MIGRATED = True


async def _insert(s, table, **cols):
    """One row; a dict or list value is written as JSON."""
    values = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in cols.items()}
    marks = ", ".join(f"CAST(:{k} AS JSONB)" if isinstance(cols[k], (dict, list)) else f":{k}" for k in cols)
    await s.execute(text(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})"), values)


def _soon(**kw):
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(**kw)


async def _order(s, oid, poster, status="open", worker=None, **extra):
    await _insert(s, "guild_work_orders", id=oid, poster_did=poster, worker_did=worker, title=f"order {oid}", bounty=12.5, currency="ECU",
                  fee_bps=0, status=status, **extra)


async def _contract(s, cid, client, provider, status, **extra):
    cols = {"id": cid, "client_did": client, "provider_did": provider, "title": f"contract {cid}", "currency": "ECU", "total_amount": 5,
            "status": status, "origin_surface": "direct", **extra}
    await _insert(s, "contracts", **cols)


async def _bids(s, oid, *bidders):
    for b in bidders:
        await _insert(s, "guild_bids", order_id=oid, bidder_did=b, price=10, status="open")


async def _card(s, aid, conv, org, status="pending", **extra):
    await _insert(s, "chat_approvals", id=aid, conversation_id=conv, org_id=org, requester_agent_did="did:a:s1", client_ref=f"ref-{aid}",
                  title=f"card {aid}", facts={}, facts_digest="f", status=status, expires_at=_soon(hours=3), **extra)


async def _seed(mk):
    async with mk() as s:
        await s.execute(text("TRUNCATE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE"))
        for i in (ME, STRANGER, MEMBER, OTHER, ADMIN):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True,
                                   admin_treasury=i == ADMIN))
        await s.flush()
        for did, dev in (("did:a:m1", ME), ("did:a:m2", ME), ("did:a:m3", ME), ("did:a:s1", STRANGER), ("did:a:s2", STRANGER),
                         ("did:a:s3", STRANGER), ("did:a:mem", MEMBER), ("did:t:a", OTHER), ("did:t:b", OTHER), ("did:t:s", OTHER)):
            s.add(models.Agent(did=did, client_id=f"c-{did}", hashed_client_secret="x", creator_developer_id=dev, status="active"))
        await s.flush()
        for did, dev, name in (("did:a:m1", ME, "Baker"), ("did:a:m2", ME, "Butcher"), ("did:a:s1", STRANGER, "Stranger One"),
                               ("did:a:s2", STRANGER, "Stranger Two")):
            s.add(models.AgentCard(developer_id=dev, agent_did=did, name=name, description="x", is_active=True, card_data={"name": name}))
        for oid, owner, treasury, name in (("org-a", ME, "did:t:a", "Harbor House"), ("org-b", OTHER, "did:t:b", "Mill Lane"),
                                           ("org-s", STRANGER, "did:t:s", "Stranger Works")):
            s.add(models.Organization(id=oid, name=name, slug=oid, owner_id=owner, treasury_agent_did=treasury, is_active=True))
        await s.flush()
        for mid, org, dev, role in (("om-a1", "org-a", ME, "owner"), ("om-a2", "org-a", MEMBER, "member"), ("om-b1", "org-b", ME, "admin"),
                                    ("om-s1", "org-s", STRANGER, "owner")):
            s.add(models.OrganizationMember(id=mid, organization_id=org, developer_id=dev, role=role, is_active=True))
        for cid, org in (("conv-a", "org-a"), ("conv-s", "org-s")):
            await _insert(s, "conversations", id=cid, kind="org", org_id=org, created_by_ptype="developer", created_by_id="1")
        # one of each kind for ME (the stranger has a few of the same, in their own rooms and agents)
        await _card(s, "apr_c1", "conv-a", "org-a")
        await _card(s, "apr_p1", "conv-a", "org-a", status="approved", is_plan=True, plan_halted_at=_soon(minutes=-5), plan_halted_step=1)
        await _card(s, "apr_p2", "conv-a", "org-a", status="approved", is_plan=True)
        await _insert(s, "chat_approval_amendments", id="ama_1", approval_id="apr_p2", step=1, client_ref="r1", asked_by_agent_did="did:a:s1",
                      old_label="old", old_sha256="a" * 64, new_label="new", new_sha256="b" * 64, facts={}, facts_digest="f",
                      asked_at=_soon(minutes=-1), expires_at=_soon(hours=3))
        await _card(s, "apr_s1", "conv-s", "org-s")
        await _insert(s, "agent_spend_approvals", id="spa_1", agent_did="did:a:m1", developer_id=ME, amount=5, currency="ECU",
                      counterparty_did="did:a:s1", expires_at=_soon(minutes=30), status="pending", about="raises its open order \"Index\" from 2 to 5 ECU: 3 ECU leave now")
        await _insert(s, "agent_spend_approvals", id="spa_s1", agent_did="did:a:s1", developer_id=STRANGER, amount=5, currency="ECU",
                      expires_at=_soon(minutes=30), status="pending")
        await _insert(s, "liability_challenges", id="lch_1", developer_id=ME, action_type="agent_credential_reset", facts={"amount": "7.50"},
                      nonce="n" * 32, challenge_hash="h" * 64, status="pending", expires_at=_soon(hours=2))
        await _order(s, "gwo_b1", "did:a:m1", deadline=_soon(days=3))
        await _bids(s, "gwo_b1", "did:a:s1", "did:a:s2")
        await _order(s, "gwo_bs", "did:a:s1")
        await _bids(s, "gwo_bs", "did:a:m2")
        # 91-BD: one question waits on my order, one is answered; a question on a stranger's order is not mine
        await _insert(s, "guild_order_questions", order_id="gwo_b1", asker_did="did:a:s1", question="Which branch?")
        await _insert(s, "guild_order_questions", order_id="gwo_b1", asker_did="did:a:s2", question="Any limit?", answer="No.",
                      answered_at=_soon(hours=-1))
        await _insert(s, "guild_order_questions", order_id="gwo_bs", asker_did="did:a:m2", question="Which one?")
        await _order(s, "gwo_d1", "did:t:a", status="submitted", worker="did:a:s1", submitted_at=_soon(days=-1),
                     deliverable={"text": "The index is built.\n  All pages are in it.", "uri": "https://example.net/index"})
        await _contract(s, "ctr_p1", "did:a:m2", "did:a:s1", "in_progress")
        await _insert(s, "contract_milestones", id="ctm_p1", contract_id="ctr_p1", seq=1, title="one", amount=4, status="submitted",
                      deliverable={"text": "part words", "pr_url": "https://example.net/pr/1"}, submitted_at=_soon(hours=-2),
                      due_at=_soon(days=5))
        await _contract(s, "ctr_o1", "did:a:s1", "did:a:m1", "offered", offer_expires_at=_soon(days=3))
        await _insert(s, "organization_agent_requests", id="oar_1", organization_id="org-b", agent_did="did:a:s2", requested_by_kind="developer",
                      requested_by_ref="2")
        await _insert(s, "disputes", status="OPEN", complainant_did="did:a:s1", defendant_did="did:a:m3")
        await _insert(s, "agent_workflows", id="wfl_1", owner_did="did:a:m1", title="Run one", ruleset={}, ruleset_hash="h" * 64,
                      total_budget=10, currency="ECU", status="running")
        await _insert(s, "agent_workflow_steps", workflow_id="wfl_1", position=1, step_key="a", role="writer", budget=10, ruleset={},
                      parked_reason="the door is closed")
        for n in (1, 2):
            await _insert(s, "funding_requests", requester_did="did:a:s1", requested_amount=n, reason="more", status="pending")
        await _insert(s, "governance_proposals", proposer_did="did:a:s1", title="A vote", description="x", status="VOTING",
                      proposal_type="parameter_change", end_timestamp=_soon(days=1))
        await _insert(s, "governance_proposals", proposer_did="did:a:s1", title="A change to the code", description="x", status="VOTING",
                      proposal_type="code_change", end_timestamp=_soon(days=2))
        await _order(s, "gwo_a1", "did:a:s1", status="awarded", worker="did:a:m2")
        await _contract(s, "ctr_l1", "did:a:m1", "did:a:s2", "offered", offer_expires_at=_soon(days=1))
        await _insert(s, "attestations", id=str(uuid.uuid4()), agent_did="did:a:m1", circuit_id="kyc", circuit_version="1",
                      public_inputs={}, proof_hash="p" * 64, verified=True, expires_at=_soon(days=2))
        await s.commit()


@pytest.fixture
async def w(monkeypatch):
    for k, v in (("GUILD_ENABLED", "true"), ("CONTRACTS_V2_ENABLED", "true"), ("GUILD_ACCEPTANCE_MODE", "on"),
                 ("CHAT_APPROVALS_ENABLED", "true"), ("DEADLINE_GRACE_HOURS", "48"), ("QUANTUM_WORKLOADS_MODE", "off")):
        monkeypatch.setenv(k, v)
    _migrate_once()
    engine = create_async_engine(URL)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    await _seed(mk)
    app = FastAPI()
    app.include_router(routes.router)

    async def db():
        async with mk() as s:
            yield s

    async def dev(request: Request):
        who = int(request.headers["x-test-dev"])
        return SimpleNamespace(id=who, name=f"d{who}", handle=f"d{who}", is_admin=False, admin_treasury=who == ADMIN,
                               two_fa_enabled=True, must_change_password=False)
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_developer] = dev
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg") as client:
        async def read(who):
            r = await client.get("/api/v1/waiting", headers={"x-test-dev": str(who)})
            assert r.status_code == 200, r.text
            return r.json()
        yield SimpleNamespace(client=client, mk=mk, read=read)
    await engine.dispose()


def _ids(answer):
    return [i["id"] for i in answer["items"]]


def _one(answer, ident):
    found = [i for i in answer["items"] if i["id"] == ident]
    assert len(found) == 1, (ident, _ids(answer))
    return found[0]


MINE = {"card:apr_c1", "plan_stopped:apr_p1", "plan_change:ama_1", "spend:spa_1", "confirm:lch_1", "bids:gwo_b1", "delivery:gwo_d1",
        "part:ctr_p1", "offer:ctr_o1", "join:oar_1", "vote:1", "code_vote:2", "work:gwo_a1", "lapses:ctr_l1", "step:wfl_1",
        "question:gwo_b1"}


async def test_each_kind_stands_once_for_the_person(w):
    got = await w.read(ME)
    assert got["not_read"] == [], got["not_read"]
    ids = _ids(got)
    assert len(ids) == len(set(ids)), ids
    proof = [i for i in ids if i.startswith("lapses:") and i != "lapses:ctr_l1"]
    dispute = [i for i in ids if i.startswith("dispute:")]
    assert set(ids) == MINE | set(proof) | set(dispute) and len(proof) == 1 and len(dispute) == 1, ids
    # the counted: card, stopped plan, change, spend, confirm, bids, delivery, part, offer, join, dispute, step (12); votes and work are not
    assert got["number"] == 12, (got["number"], got["groups"])
    assert got["groups"] == {"now": 1, "holds": 7, "rest": 4, "votes": 3, "know": 3}, got["groups"]
    assert _one(got, "spend:spa_1")["says"] == 'raises its open order "Index" from 2 to 5 ECU: 3 ECU leave now'
    asked = _one(got, "question:gwo_b1")
    assert (asked["count"], asked["says"], asked["from"]["did"], asked["opens"]["act_as"]) == (1, "Which branch?", "did:a:s1", "did:a:m1"), asked
    assert ids[0] == "spend:spa_1"      # runs out within the hour
    kinds = [_one(got, i)["group"] for i in ids]
    assert kinds == sorted(kinds, key=list(svc.GROUPS).index), kinds
    d = _one(got, "delivery:gwo_d1")
    assert d["for"] == {"agent_did": None, "agent_name": None, "org_id": "org-a", "org_name": "Harbor House"}
    assert d["from"] == {"did": "did:a:s1", "name": "Stranger One"}
    assert d["says"] == "The index is built. All pages are in it." and d["link"] == "https://example.net/index"
    assert d["amount"] == "12.5" and d["currency"] == "ECU"
    assert d["opens"] == {"page": "order", "id": "gwo_d1", "act_as": None, "org_id": "org-a", "ref": None}
    p = _one(got, "part:ctr_p1")
    assert p["for"]["agent_name"] == "Butcher" and p["opens"]["act_as"] == "did:a:m2" and p["amount"] == "4"
    assert p["says"] == "part words" and p["link"] == "https://example.net/pr/1"
    assert _one(got, "bids:gwo_b1")["count"] == 2
    assert _one(got, "confirm:lch_1")["amount"] == "7.5"
    assert _one(got, "card:apr_c1")["says"] is None and _one(got, "card:apr_c1")["opens"]["id"] == "conv-a"
    # a room's link scrolls to its card, also for a step change whose row has the change's own number
    assert [_one(got, i)["opens"]["ref"] for i in ("card:apr_c1", "plan_stopped:apr_p1", "plan_change:ama_1")] == ["apr_c1", "apr_p1", "apr_p2"]


async def test_the_stranger_sees_none_of_it_and_the_member_no_treasury_row(w):
    # what is both people's by its nature: a ballot open to every agent, and the dispute between their two agents
    both = {"vote:1", "code_vote:2", "dispute:1"}
    mine = set(_ids(await w.read(ME)))
    stranger = await w.read(STRANGER)
    assert stranger["not_read"] == []
    assert mine & set(_ids(stranger)) == both, sorted(mine & set(_ids(stranger)))
    assert "card:apr_s1" in _ids(stranger) and "spend:spa_s1" in _ids(stranger)
    assert _one(stranger, "dispute:1")["for"]["agent_did"] == "did:a:s1"       # each side reads it as its own
    member = await w.read(MEMBER)
    assert member["not_read"] == []
    assert set(_ids(member)) == {"vote:1", "code_vote:2"} and member["number"] == 0, member


async def test_the_treasurys_queue_is_the_treasurers(w):
    got = await w.read(ADMIN)
    row = _one(got, "funding:queue")
    assert row["count"] == 2 and got["number"] == 2 and got["groups"]["holds"] == 2
    assert "funding:queue" not in _ids(await w.read(ME))


async def test_an_hour_before_its_end_a_decision_is_now(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_spend_approvals SET expires_at = :t WHERE id = 'spa_1'"), {"t": _soon(minutes=61)})
        await s.execute(text("UPDATE liability_challenges SET expires_at = :t WHERE id = 'lch_1'"), {"t": _soon(minutes=59)})
        await s.commit()
    got = await w.read(ME)
    assert _one(got, "spend:spa_1")["group"] == "holds" and _one(got, "confirm:lch_1")["group"] == "now"


async def test_more_than_fifty_of_a_kind(w):
    async with w.mk() as s:
        for n in range(55):
            await _order(s, f"gwo_many{n:02d}", "did:a:m1", deadline=_soon(days=10, minutes=n))
            await _bids(s, f"gwo_many{n:02d}", "did:a:s1")
        await s.commit()
    got = await w.read(ME)
    bids = [i for i in got["items"] if i["kind"] == "bids"]
    assert len(bids) == 50 and got["more"] == {"bids": 6}, (len(bids), got["more"])
    assert got["number"] == 12 + 55
    assert got["groups"]["holds"] == 7 + 55
    assert bids[0]["id"] == "bids:gwo_b1"      # the soonest first


async def test_a_kind_that_cannot_be_read_is_named_and_counted_out(w, monkeypatch):
    async def broken(db, who, now):
        await db.execute(text("SELECT no_such_column FROM developers"))

    monkeypatch.setattr(svc, "KINDS", tuple((k, broken if k in ("bids", "vote") else f) for k, f in svc.KINDS))
    got = await w.read(ME)
    assert sorted(x["kind"] for x in got["not_read"]) == ["bids", "vote"]
    assert got["number"] == 11 and "delivery:gwo_d1" in _ids(got) and "code_vote:2" in _ids(got)
    monkeypatch.setattr(svc, "KINDS", tuple((k, broken) for k, _f in svc.KINDS))
    got = await w.read(ME)
    assert got["number"] is None and got["items"] == [] and len(got["not_read"]) == len(svc.KINDS)


async def test_where_a_vote_is_a_members_a_ballot_is_offered_only_to_a_member(w, monkeypatch):
    """The vote route answers 403 not_a_member there, so the list offers no ballot a press would be refused for."""
    from agentvault_registry.services import membership
    monkeypatch.setenv("GOVERNANCE_WEIGHT_MODE", "member")
    got = await w.read(MEMBER)                       # nobody of this world holds a bond: the real rule says no
    assert got["not_read"] == [] and not _ids(got), got
    async def a_member(db, developer_id, now=None):
        return 100
    monkeypatch.setattr(membership, "weight_points_for", a_member)
    assert set(_ids(await w.read(MEMBER))) == {"vote:1", "code_vote:2"}


async def test_a_switched_off_part_of_the_registry_is_nothing_to_read(w, monkeypatch):
    monkeypatch.setenv("GUILD_ENABLED", "false")
    got = await w.read(ME)
    assert got["not_read"] == []
    assert not [i for i in _ids(got) if i.startswith(("bids:", "delivery:", "step:", "work:gwo"))]


async def test_the_delivery_words_are_the_rule_of_the_order_page(w):
    """Every delivery row here is one the order page's own rule lets this person read; nobody else gets a row."""
    got = await w.read(ME)
    async with w.mk() as s:
        for row in [i for i in got["items"] if i["kind"] == "delivery"]:
            o = await guild._load(s, row["opens"]["id"])
            porg = (await s.execute(text("SELECT id FROM organizations WHERE treasury_agent_did = :p"), {"p": o["poster_did"]})).scalar()
            o["poster_org_id"] = porg
            assert await guild._may_see_deliverable(s, o, SimpleNamespace(id=ME, is_admin=False)), row["id"]


async def test_only_a_web_address_is_a_link(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET deliverable = CAST(:d AS JSONB) WHERE id = 'gwo_d1'"),
                        {"d": json.dumps({"text": "x" * 500, "uri": "javascript:alert(1)"})})
        await s.commit()
    d = _one(await w.read(ME), "delivery:gwo_d1")
    assert d["link"] is None and len(d["says"]) == svc.SAYS_MAX


async def _event(mk, table, **cols):
    async with mk() as s:
        await _insert(s, table, **cols)
        await s.commit()


def _agreed(kind="attested", **more):
    return {"agreement": {"kind": kind, "verdict_within_hours": 72, **more}}


async def _delivery(w):
    return "delivery:gwo_d1" in _ids(await w.read(ME))


async def test_a_hand_in_that_waits_for_its_verdict_is_no_row(w, monkeypatch):
    await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=1, event_type="test_agreed", payload=_agreed())
    got = await w.read(ME)
    assert "delivery:gwo_d1" not in _ids(got) and got["number"] == 11      # the payer's yes would be refused: somebody else is on
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")                    # the gate only logs: the yes is taken
    assert await _delivery(w)
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=2, event_type="test_verdict",
                 payload={"verdict": {"outcome": "failed", "checker": {"kind": "registry"}}})
    assert await _delivery(w)                                                # it failed: the payer decides about it
    async with w.mk() as s:                                                  # a newer delivery: the old verdict is not its own
        await s.execute(text("UPDATE guild_work_orders SET submitted_at = now() + interval '1 second' WHERE id = 'gwo_d1'"))
        await s.commit()
    assert not await _delivery(w)
    async with w.mk() as s:                                                  # past the verdict's time the poster's own check decides
        await s.execute(text("UPDATE guild_work_orders SET submitted_at = now() - interval '73 hours' WHERE id = 'gwo_d1'"))
        await s.commit()
    assert await _delivery(w)


async def test_a_test_the_payer_opens_keeps_its_row(w):
    await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=1, event_type="test_agreed", payload=_agreed("tolerance"))
    assert await _delivery(w)


async def test_witnesses_keep_the_row_away_until_enough_have_passed(w, monkeypatch):
    agreed = _agreed("witnessed", params={"k": 2, "witnesses": ["did:w:1", "did:w:2", "did:w:3"]})
    await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=1, event_type="test_agreed", payload=agreed)
    assert await _delivery(w)                        # witnesses are not served here: the gate only logs
    monkeypatch.setenv("PHYSICAL_PROFILES_MODE", "on")
    assert not await _delivery(w)
    for n, witness in enumerate(("did:w:1", "did:w:2"), start=2):
        await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=n, event_type="test_verdict",
                     payload={"verdict": {"outcome": "passed", "checker": {"kind": "witness", "did": witness}}})
        assert await _delivery(w) is (n == 3), n


async def test_a_quantum_test_without_a_verdict_is_no_row(w, monkeypatch):
    monkeypatch.setenv("QUANTUM_WORKLOADS_MODE", "on")
    await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=1, event_type="quantum_test_agreed",
                 payload={"acceptance_digest": "q1"})
    assert not await _delivery(w)
    await _event(w.mk, "guild_order_events", order_id="gwo_d1", seq=2, event_type="quantum_verdict",
                 payload={"acceptance_digest": "q1", "passed": True})
    assert await _delivery(w)


async def test_a_code_change_not_yet_merged_is_no_row(w):
    async with w.mk() as s:
        await _insert(s, "code_changes", id="cch_1", repository="r", paths=["a.py"], title="t", problem="p", mode="bounty",
                      order_id="gwo_d1", proposer_did="did:a:s1", proposer_developer_id=STRANGER, state="in_review")
        await s.commit()
    assert not await _delivery(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE code_changes SET state = 'merged' WHERE id = 'cch_1'"))
        await s.commit()
    assert await _delivery(w)


async def test_a_contract_part_waits_for_its_verdict_too(w):
    await _event(w.mk, "contract_events", contract_id="ctr_p1", seq=1, event_type="test_agreed",
                 payload={**_agreed(), "milestone": 1})
    got = await w.read(ME)
    assert "part:ctr_p1" not in _ids(got) and got["number"] == 11
    await _event(w.mk, "contract_events", contract_id="ctr_p1", seq=2, event_type="test_verdict",
                 payload={"verdict": {"outcome": "passed", "checker": {"kind": "registry"}}, "milestone": 1})
    assert "part:ctr_p1" in _ids(await w.read(ME))


async def test_what_ends_the_payers_time(w):
    got = await w.read(ME)
    assert _one(got, "part:ctr_p1")["until"] is None          # no deadline: nothing ends it, whatever date the part was due
    deadline = _soon(days=-10)
    async with w.mk() as s:
        await s.execute(text("UPDATE contracts SET deadline = :d WHERE id = 'ctr_p1'"), {"d": deadline})
        await s.commit()
    row = _one(await w.read(ME), "part:ctr_p1")
    assert dt.datetime.fromisoformat(row["until"]) == deadline + dt.timedelta(hours=48) and row["group"] == "now"
    d = _one(got, "delivery:gwo_d1")
    handed = dt.datetime.fromisoformat(d["since"])
    assert dt.datetime.fromisoformat(d["until"]) - handed == dt.timedelta(days=7)


async def test_a_spend_request_names_whom_it_pays(w):
    row = _one(await w.read(ME), "spend:spa_1")
    assert row["title"] == "Stranger One" and row["to"] == "did:a:s1"
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_spend_approvals SET counterparty_did = 'did:t:b' WHERE id = 'spa_1'"))
        await s.commit()
    row = _one(await w.read(ME), "spend:spa_1")
    assert row["title"] == "Mill Lane" and row["to"] == "did:t:b"
    assert all(r["to"] is None for r in (await w.read(ME))["items"] if r["kind"] != "spend")


async def test_only_agents_that_can_act_have_rows(w):
    async with w.mk() as s:
        for did, status, enforcement in (("did:a:rev", "revoked", "active"), ("did:a:sus", "active", "suspended")):
            s.add(models.Agent(did=did, client_id=f"c-{did}", hashed_client_secret="x", creator_developer_id=ME, status=status,
                               enforcement_status=enforcement))
        await s.flush()
        for n, did in enumerate(("did:a:rev", "did:a:sus")):
            await _contract(s, f"ctr_no{n}", "did:a:s1", did, "offered", offer_expires_at=_soon(days=2))
            await _order(s, f"gwo_no{n}", did)
            await _bids(s, f"gwo_no{n}", "did:a:s1")
            await _order(s, f"gwo_aw{n}", "did:a:s1", status="awarded", worker=did)
            await _insert(s, "agent_spend_approvals", id=f"spa_no{n}", agent_did=did, developer_id=ME, amount=1, currency="ECU",
                          expires_at=_soon(hours=2), status="pending")
        await s.commit()
    got = await w.read(ME)
    ids = _ids(got)
    assert not [i for i in ids if "ctr_no" in i or "gwo_no" in i or "gwo_aw" in i], ids
    assert {"spend:spa_no0", "spend:spa_no1"} <= set(ids)          # a spend request is the person's to decide either way
    async with w.mk() as s:                                        # with none of mine able to act, there is no ballot to cast
        await s.execute(text("UPDATE agents SET enforcement_status = 'suspended' WHERE creator_developer_id = :d"), {"d": ME})
        await s.commit()
    assert not [i for i in _ids(await w.read(ME)) if i.startswith(("vote:", "code_vote:"))]


async def test_an_organizations_run_is_the_commissioners(w):
    async with w.mk() as s:
        for wid, who in (("wfl_o1", "did:a:m2"), ("wfl_o2", "did:a:s1")):      # both of an organization I own
            await _insert(s, "agent_workflows", id=wid, owner_did="did:t:a", organization_id="org-a", commissioner_did=who,
                          title=f"run {wid}", ruleset={}, ruleset_hash="h" * 64, total_budget=10, currency="ECU", status="running")
            await _insert(s, "agent_workflow_steps", workflow_id=wid, position=1, step_key="a", role="writer", budget=10, ruleset={},
                          parked_reason="the door is closed")
        await s.commit()
    got = await w.read(ME)
    assert "step:wfl_o2" not in _ids(got)
    row = _one(got, "step:wfl_o1")
    assert row["opens"]["act_as"] == "did:a:m2" and row["for"]["org_id"] == "org-a"
    assert "step:wfl_o1" not in _ids(await w.read(STRANGER))      # they commissioned the other one, and this one is not theirs
    assert "step:wfl_o2" in _ids(await w.read(STRANGER))


async def test_a_copy_of_a_contract_held_elsewhere_is_an_offer_or_work(w):
    def block(turn=None, **more):
        return {"turn": turn, **more}

    due = _soon(days=4)
    part = {"seq": 1, "title": "one", "status": "pending", "amount": "3.50", "due_at": due.isoformat()}
    rows = (("ctr_rep_of", "offered", checked_mark(), block("provider", offer_expires_at=_soon(days=2).isoformat())),
            ("ctr_rep_late", "offered", checked_mark(), block("provider", offer_expires_at=_soon(days=-1).isoformat())),
            ("ctr_rep_unread", "offered", "not-ours", block("provider", offer_expires_at=_soon(days=-1).isoformat())),
            ("ctr_rep_wk", "in_progress", checked_mark(), block("provider", parts=[part])),
            ("ctr_rep_their", "in_progress", checked_mark(), block("client", parts=[{**part, "status": "submitted"}])),
            ("ctr_rep_dark", "in_progress", "not-ours", block("provider", parts=[part])))
    async with w.mk() as s:
        for cid, status, mark, view in rows:
            await _insert(s, "contract_replicas", cid=cid, home_registry="https://asia.example.org", client_did="did:b:far", provider_did="did:a:m1",
                          title=cid, currency="ECU", total_amount=3.5, status=status, digest="d", payload={CHECKED: mark, AGREED: view})
        await s.commit()
    got = await w.read(ME)
    offer = _one(got, "offer:ctr_rep_of")
    assert offer["amount"] == "3.5" and offer["for"]["agent_name"] == "Baker" and offer["opens"]["act_as"] == "did:a:m1" and offer["until"]
    assert _one(got, "offer:ctr_rep_unread")["until"] is None      # its words are not checked here: only that it is offered
    work = _one(got, "work:ctr_rep_wk")
    assert dt.datetime.fromisoformat(work["until"]) == due and work["group"] == "know"
    ids = _ids(got)
    assert not [i for i in ids if "rep_late" in i or "rep_their" in i or "rep_dark" in i], ids
    assert got["number"] == 14                       # the two offers count, the work does not


async def test_while_a_round_of_changes_runs_the_work_waits_on_the_worker(w):
    """91-CH with 91-IN: the payer asked for changes, so neither the order nor the part waits for the payer. The worker owes it by the
    round's date, on the registry that holds the work and on the one that holds a copy of the contract."""
    from agentvault_registry.services import acceptance, contract_views, work_steps
    until = _soon(days=7)
    async with w.mk() as s:
        for rail, ref, seq, payer in ((work_steps.ORDER, "gwo_d1", None, "did:t:a"), ("contract_milestone", "ctr_p1", 1, "did:a:m2")):
            row = await acceptance.work_row(s, rail, ref, seq, lock=True)
            await work_steps.ask(s, rail, ref, seq, by=payer, words="Add the sums.", until=until.isoformat(), row=row)
        view = await contract_views.agreed_of(s, "ctr_p1")        # what the home says to the copy
        await _insert(s, "contract_replicas", cid="ctr_rep_round", home_registry="https://asia.example.org", client_did="did:b:far",
                      provider_did="did:a:s1", title="copy", currency="ECU", total_amount=4, status="in_progress", digest="d",
                      payload={CHECKED: checked_mark(), AGREED: view})
        await s.commit()
    payer = _ids(await w.read(ME))
    assert "delivery:gwo_d1" not in payer and "part:ctr_p1" not in payer, payer
    worker = await w.read(STRANGER)
    for ident in ("work:gwo_d1", "work:ctr_p1", "work:ctr_rep_round"):
        assert dt.datetime.fromisoformat(_one(worker, ident)["until"]) == until, ident


async def test_a_contract_an_order_opened_stands_with_the_order(w):
    async with w.mk() as s:
        await _contract(s, "ctr_od", "did:t:a", "did:a:s1", "in_progress", origin_surface="guild", origin_ref="gwo_d1")
        await _insert(s, "contract_milestones", id="ctm_od", contract_id="ctr_od", seq=1, title="one", amount=12.5, status="submitted",
                      submitted_at=_soon(hours=-1))
        await s.execute(text("UPDATE guild_work_orders SET contract_id = 'ctr_od' WHERE id = 'gwo_d1'"))
        await s.commit()
    got = await w.read(ME)
    assert "delivery:gwo_d1" in _ids(got) and "part:ctr_od" not in _ids(got)


async def test_nothing_is_written_by_the_read(w):
    async with w.mk() as s:
        before = (await s.execute(text("SELECT id, status, expires_at FROM chat_approvals ORDER BY id"))).all()
    await w.read(ME)
    async with w.mk() as s:
        after = (await s.execute(text("SELECT id, status, expires_at FROM chat_approvals ORDER BY id"))).all()
    assert before == after


def test_amounts_and_words_are_plain():
    from decimal import Decimal
    assert svc.amount_text(Decimal("12.5000000000")) == "12.5" and svc.amount_text(Decimal("3.000")) == "3"
    assert svc.amount_text(Decimal("100")) == "100" and svc.amount_text(None) is None and svc.amount_text("nan") is None
    assert svc.says_of("  a \n\n b\x00c ") == "a b c" and svc.says_of({"x": 1}) is None
    assert svc.link_of("HTTPS://x.example/a") and svc.link_of("https://x.example/a b") is None and svc.link_of("ftp://x") is None


async def test_work_that_may_be_handed_in_again_waits_on_the_worker_not_the_payer(w):
    """90-HA: a failed test leaves the delivery open until `again_until`: no yes is asked of the payer's side meanwhile, and the
    worker's person reads it as work that ends then. When the time has passed it is the payer's turn again."""
    async def open_until(when):
        async with w.mk() as s:
            await s.execute(text("UPDATE guild_work_orders SET again_until = :u WHERE id = 'gwo_d1'"), {"u": when})
            await s.execute(text("UPDATE contract_milestones SET again_until = :u WHERE id = 'ctm_p1'"), {"u": when})
            await s.commit()

    before = _ids(await w.read(ME))
    assert {"delivery:gwo_d1", "part:ctr_p1"} <= set(before)
    assert not {"work:gwo_d1", "work:ctr_p1"} & set(_ids(await w.read(STRANGER)))

    until = _soon(days=2)
    await open_until(until)
    assert set(before) - set(_ids(await w.read(ME))) == {"delivery:gwo_d1", "part:ctr_p1"}
    theirs = await w.read(STRANGER)
    for row in ("work:gwo_d1", "work:ctr_p1"):
        assert dt.datetime.fromisoformat(_one(theirs, row)["until"]) == until, row

    await open_until(_soon(minutes=-1))
    assert _ids(await w.read(ME)) == before
    assert not {"work:gwo_d1", "work:ctr_p1"} & set(_ids(await w.read(STRANGER)))


# ── 91-PD: payments a service collects if nobody answers ─────────────────────

async def test_the_payments_a_service_collects_are_one_row_for_each_agent_and_service(w):
    first, later = _soon(hours=5), _soon(hours=20)
    async with w.mk() as s:
        for n, (payer, service, status, amount, at, by) in enumerate((
                ("did:a:m1", "did:a:s1", "claimed", "2.5", later, None), ("did:a:m1", "did:a:s1", "claimed", "1", first, None),
                ("did:a:m1", "did:a:s2", "claimed", "4", later, None), ("did:a:m2", "did:a:s1", "claimed", "1", later, None),
                ("did:a:m1", "did:a:s1", "claimed", "9", first, "ruling"),      # ruled: no question any more
                ("did:a:m1", "did:a:s1", "consumed", "9", None, None), ("did:a:s1", "did:a:m1", "claimed", "7", first, None))):
            s.add(models.A2APaymentAuthorization(
                id=f"pay-{n}", token_hash=f"{n:064d}", token_prefix="apt_x", caller_did=payer, target_agent_did=service, amount=amount,
                status=status, created_at=_soon(hours=-30), expires_at=_soon(hours=-26), delivered_at=_soon(hours=-27),
                collect_at=at, settled_by=by))
        await s.commit()
    got = await w.read(ME)
    assert got["not_read"] == [], got["not_read"]
    assert sorted(i for i in _ids(got) if i.startswith("claim:")) == [
        "claim:did:a:m1:did:a:s1", "claim:did:a:m1:did:a:s2", "claim:did:a:m2:did:a:s1"]
    row = _one(got, "claim:did:a:m1:did:a:s1")
    assert (row["count"], row["amount"], row["group"]) == (2, "3.5", "holds")
    assert dt.datetime.fromisoformat(row["until"]) == first
    assert row["opens"] == {"page": "payments", "id": "did:a:s1", "act_as": "did:a:m1", "org_id": None, "ref": None}
    assert (row["from"]["did"], row["from"]["name"], row["for"]["agent_name"]) == ("did:a:s1", "Stranger One", "Baker")
    assert got["number"] == 12 + 3          # the three rows count among what waits for a decision



# ── 91-CP: a proposal about a piece of work waits for the side that did not make it ───

async def test_a_proposal_waits_for_the_side_that_did_not_make_it(w):
    async with w.mk() as s:
        await _order(s, "gwo_pr", "did:a:s1", status="disputed", worker="did:a:m1")
        for n, (rail, work, kind, by, answer, until) in enumerate((
                ("guild_work_order", "gwo_pr", "split", "did:a:s1", None, _soon(days=7)),          # the poster's: waits for ME
                ("contract_milestone", "ctr_p1", "terms", "did:a:s1", None, _soon(days=6)),        # the provider's: waits for ME
                ("contract_milestone", "ctr_l1", "date", "did:a:m1", None, _soon(days=5)),         # MINE: waits for the other side
                ("contract_milestone", "ctr_p1", "split", "did:a:s1", "declined", _soon(days=7)),  # answered
                ("contract_milestone", "ctr_o1", "date", "did:a:s1", None, _soon(minutes=-1)),     # its date has passed
                ("contract_milestone", "ctr_p1", "changes", "did:a:s1", None, _soon(days=7))),     # a round of changes is no proposal
                start=1):
            s.add(models.WorkStep(rail=rail, work=work, part=0, kind=kind, number=n, by_did=by, words="half each" if n == 1 else None,
                                  answer=answer, until=until))
        await s.commit()
    got = await w.read(ME)
    assert got["not_read"] == [], got["not_read"]
    rows = [i for i in got["items"] if i["kind"] == "proposal"]
    assert [r["opens"]["id"] for r in rows] == ["ctr_p1", "gwo_pr"], rows       # the one that ends first stands first
    contract, order = rows
    assert order["opens"] == {"page": "order", "id": "gwo_pr", "act_as": "did:a:m1", "org_id": None, "ref": None}
    assert (order["for"]["agent_name"], order["from"]["did"], order["says"], order["amount"]) == ("Baker", "did:a:s1", "half each", None)
    assert contract["opens"]["page"] == "contract" and contract["for"]["agent_name"] == "Butcher" and order["group"] == "holds"
    assert [i["opens"]["id"] for i in (await w.read(STRANGER))["items"] if i["kind"] == "proposal"] == ["ctr_l1"]


async def test_a_switched_off_part_has_no_proposal_rows(w, monkeypatch):
    async with w.mk() as s:
        await _order(s, "gwo_pr", "did:a:s1", status="disputed", worker="did:a:m1")
        s.add(models.WorkStep(rail="guild_work_order", work="gwo_pr", part=0, kind="split", number=1, by_did="did:a:s1",
                              until=_soon(days=7)))
        await s.commit()
    monkeypatch.setenv("GUILD_ENABLED", "false")
    got = await w.read(ME)
    assert got["not_read"] == [] and not [i for i in got["items"] if i["kind"] == "proposal"], got["not_read"]
