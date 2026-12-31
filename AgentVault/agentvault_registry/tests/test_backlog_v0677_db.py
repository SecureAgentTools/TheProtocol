"""V0677 77-B1 (order gwo_4dc3de3b1963d721b364bffb; sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B1): the backlog on a REAL
PostgreSQL, through the real route functions of the registry that governs code.

The design's B1 proof:
  - no link answers 403 with the sentence; a paused link reads and cannot act (every act: a proposal, a hand, a decider's acceptance and the
    security-sensitive mark, the one act that asks the gate itself);
  - an item is on no board, here or on the other frame: the Guild's board and the federated board (what another frame's network board reads)
    list none, a bid on an item's id finds no order, no order or bid row exists after every act, and no act calls out of the process (no
    ledger call, so no unit moves).
Around it:
  - propose, accept, drop with a reason, raise a hand once per person, record the release that carried it; the states refuse the rest;
  - an organization's backlog is its members' alone (a non-member, a platform administrator among them and one whose membership row is
    inactive, reads nothing and learns nothing); a guest reads and does not propose; where an organization has several release lines an
    item names one, its only line is taken, a paused line is refused;
  - who decides: the maintainer and the platform's administrators for the protocol; owners, admins and the line's leads for an organization;
  - a security-sensitive item is seen by its deciders alone (its proposer too sees it no more: the decisions, org room seq 7073), in lists
    and counts too, until its release is recorded;
  - a registry that does not govern code refuses every act with the sentence naming the one that does, and its read says it;
  - migration 0284 creates exactly what the models declare and its downgrade removes it; the tables' own checks refuse what the rules refuse;
  - a passport contributor from another registry takes part through its linked contributor account: none answers 403 with the sentence;
    linked, it reads, proposes and raises a hand; suspended at home, it reads and cannot act (two registries, the passport's own harness).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (the passport test also needs CODE_PASSPORT_TEST_DB and
CODE_PASSPORT_HOME_TEST_DB). Red before: no services/backlog, no routers/backlog, no table.
"""
from __future__ import annotations

import importlib.util
import json
from decimal import Decimal
import os
import pathlib
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import backlog as R  # noqa: E402
from agentvault_registry.services import backlog as bl  # noqa: E402

PASSPORT = bool(os.environ.get("CODE_PASSPORT_TEST_DB") and os.environ.get("CODE_PASSPORT_HOME_TEST_DB"))
if PASSPORT:   # the passport's two-registry harness (tests/test_code_passport_pg_v0667.py): its fixture `world` and its steps
    from tests.test_code_passport_pg_v0667 import _consent, _developer, _link, _set_home, world  # noqa: E402,F401

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0284_backlog_items.py"
TABLES = ("backlog_items", "backlog_hands")
ADA, BO, CY, MAINT, PAT, OWN, LEA, GUS, OUT, MEM = range(1, 11)   # OUT holds one INACTIVE membership, of org-k: a non-member still
PEOPLE = {ADA: "ada", BO: "bo", CY: "cy", MAINT: "maint", PAT: "pat", OWN: "own", LEA: "lea", GUS: "gus", OUT: "out", MEM: "mem"}
LINKED = (ADA, MAINT, PAT, OWN, LEA, GUS, OUT, MEM)          # active links; CY's is paused; BO has none
ENV = {"CODE_BACKLOG_ENABLED": "true", "CODE_CHANGES_GOVERNING_REGISTRY": "EU", "REGISTRY_FEDERATION_NAME": "EU",
       "CODE_CHANGES_MAINTAINER": str(MAINT), "REPO_ACCOUNTS_ENABLED": "true", "CODE_DISTRIBUTIONS_ENABLED": "true", "GUILD_ENABLED": "true",
       "CODE_BACKLOG_TREASURY_ORGANIZATION_ID": "org-sessions"}
ITEM = {"scope": "protocol", "title": "Success legs for two tools", "problem": "Both pass the lifecycle only on a refusal.",
        "proof": "Each tool's success leg passes in the MCP lifecycle suite.", "paths": ["agentvault_registry/tests/"], "kind": "test",
        "size": "S", "suggested_bounty": 5}


async def _fresh(url):
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    return engine


@pytest.fixture
async def reg(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    engine = await _fresh(URL)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", mk)      # 91-SI: what runs in a session of its own
    async with mk() as s:
        for i, name in PEOPLE.items():
            s.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name, is_verified=True,
                                   display_name=name.title(), admin_platform=(i == PAT)))
        await s.flush()
        for oid, name in (("org-k", "Kestrel"), ("org-solo", "Solo"), ("org-none", "Lineless"), ("org-sessions", "Sessions")):
            s.add(models.Organization(id=oid, name=name, slug=oid, owner_id=OWN))
        await s.flush()
        for org, dev, role in (("org-k", OWN, "owner"), ("org-k", LEA, "member"), ("org-k", GUS, "guest"), ("org-k", MEM, "member"),
                               ("org-solo", OWN, "owner"), ("org-solo", MEM, "member"), ("org-none", OWN, "owner"),
                               ("org-none", MEM, "member"), ("org-sessions", OWN, "owner")):
            s.add(models.OrganizationMember(id=uuid.uuid4().hex, organization_id=org, developer_id=dev, role=role, is_active=True))
        # never-do 5 reads ACTIVE memberships: OUT's one row is inactive, so OUT stays an outsider everywhere below (the review of 77-B1)
        s.add(models.OrganizationMember(id=uuid.uuid4().hex, organization_id="org-k", developer_id=OUT, role="member", is_active=False))
        s.add(models.Team(id="team-k", organization_id="org-k", name="Core"))
        await s.flush()
        s.add(models.TeamMember(id=uuid.uuid4().hex, team_id="team-k", developer_id=LEA, role="lead", is_active=True))
        for lid, org, slug, team in (("cdst_a", "org-k", "line-a", "team-k"), ("cdst_b", "org-k", "line-b", None),
                                     ("cdst_s", "org-solo", "line-s", None)):
            s.add(models.CodeDistribution(id=lid, organization_id=org, slug=slug, title=slug, base_release="V0676", open_paths=["a/"],
                                          decider_team_id=team, quorum_percent=50, pass_rule="simple", state="active",
                                          created_by_developer_id=OWN))
        for i in LINKED + (CY,):
            s.add(models.RepoAccount(developer_id=i, username=f"user-{i}", host_user_id=1000 + i, state="paused" if i == CY else "active",
                                     paused_before={"prohibit_login": False} if i == CY else None))
        s.add(models.Agent(did="did:theprotocol:eu:mem-agent", client_id="c-mem", hashed_client_secret="x", creator_developer_id=MEM,
                           status="active"))
        await s.commit()
    yield SimpleNamespace(mk=mk)
    await engine.dispose()


def _answer(resp):
    if isinstance(resp, dict):
        return 200, resp
    return resp.status_code, json.loads(resp.body or b"{}")


async def _dev(s, who):
    return await s.get(models.Developer, who) if who else None


async def propose(reg, who, **over):
    body = {**ITEM, **over}
    async with reg.mk() as s:
        return _answer(await R.propose(R.ProposeIn(**body), developer=await _dev(s, who), db=s))


async def step(reg, who, name, item_id, **body):
    async with reg.mk() as s:
        d = await _dev(s, who)
        if name == "drop":
            return _answer(await R.drop(item_id, R.DropIn(**body), developer=d, db=s))
        if name == "shipped":
            return _answer(await R.record_shipped(item_id, R.ShippedIn(**body), developer=d, db=s))
        fn = {"accept": R.accept, "hand": R.raise_hand, "sensitive": R.mark_security_sensitive}[name]
        return _answer(await fn(item_id, developer=d, db=s))


async def listing(reg, who, organization_id=None, **f):
    async with reg.mk() as s:
        return _answer(await R.list_backlog(f={"organization_id": organization_id, **f}, reader=await _dev(s, who), db=s))


async def mine(reg, who, **f):
    async with reg.mk() as s:
        return _answer(await R.my_backlog(f=f, developer=await _dev(s, who), db=s))


async def read(reg, who, item_id):
    async with reg.mk() as s:
        return _answer(await R.read_item(item_id, reader=await _dev(s, who), db=s))


def _ids(out):
    return [it["id"] for it in out["items"]]


async def _scalar(reg, sql, **kw):
    async with reg.mk() as s:
        return (await s.execute(text(sql), kw)).scalar()


# ── the gate ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_no_link_answers_403_with_the_sentence_and_a_paused_link_reads_and_cannot_act(reg):
    st, item = await propose(reg, ADA)
    assert st == 201 and item["state"] == "proposed", item
    for st, out in (await mine(reg, BO), await propose(reg, BO), await step(reg, BO, "hand", item["id"]),
                    await step(reg, BO, "sensitive", item["id"])):
        assert st == 403 and out == {"code": "repo_account_required", "detail": bl.NO_LINK}, out
    st, tab = await mine(reg, CY)                                               # a paused link reads
    assert st == 200 and tab["can_act"] is False and tab["link"]["state"] == "paused" and _ids(tab) == [item["id"]], tab
    for st, out in (await propose(reg, CY), await step(reg, CY, "hand", item["id"]),    # and does not act
                    await step(reg, CY, "sensitive", item["id"])):
        assert st == 403 and out["code"] == "repo_account_paused" and out["detail"] == bl.PAUSED, out
    st, tab = await mine(reg, ADA)
    assert st == 200 and tab["can_act"] is True and tab["link"]["state"] == "active", tab
    # the protocol's backlog stays publicly readable (the design's answer 3): signed out, or signed in without a link
    for who in (None, BO):
        st, out = await listing(reg, who)
        assert st == 200 and _ids(out) == [item["id"]], out
    async with reg.mk() as s:
        await s.execute(text("UPDATE repo_accounts SET state = 'paused', paused_before = '{}'::jsonb WHERE developer_id = :d"), {"d": PAT})
        await s.commit()
    for name in ("accept", "sensitive"):                                        # a decider's link paused: no decision either, and no mark
        st, out = await step(reg, PAT, name, item["id"])                         # (the mark asks the gate itself, not through _decision)
        assert st == 403 and out["code"] == "repo_account_paused", (name, out)
    async with reg.mk() as s:
        rows = [tuple(r) for r in (await s.execute(text("SELECT state, security_sensitive FROM backlog_items"))).all()]
    assert rows == [("proposed", False)], rows


# ── on no board ────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_item_is_on_no_board_here_or_on_the_other_frame_and_no_act_calls_out(reg, monkeypatch):
    import httpx
    from agentvault_registry.routers import guild

    async def no_wire(*a, **k):
        raise AssertionError("a backlog act called out of the process (a ledger or a peer)")
    monkeypatch.setattr(httpx.AsyncClient, "send", no_wire)
    _st, a = await propose(reg, ADA)
    _st, b = await propose(reg, MEM, scope="organization", organization_id="org-k", code_distribution="line-a", suggested_bounty=120)
    assert (await step(reg, PAT, "accept", a["id"]))[0] == 200
    assert (await step(reg, LEA, "accept", b["id"]))[0] == 200
    for who in (ADA, MEM, OUT):
        assert (await step(reg, who, "hand", a["id"]))[0] == 201
    _st, c = await propose(reg, ADA, title="dropped")
    assert (await step(reg, PAT, "drop", c["id"], reason="a duplicate"))[0] == 200
    _st, d = await propose(reg, ADA, title="shipped")
    assert (await step(reg, MAINT, "shipped", d["id"], release="V0678"))[0] == 200
    async with reg.mk() as s:
        for status in ("open", "awarded", "submitted", "completed", "cancelled", "expired"):
            assert (await guild.list_orders(status_filter=status, limit=200, db=s))["orders"] == [], status
        assert await guild.federated_board(db=s, peer_spiffe_id="spiffe://asia.test/service/registry") == {"orders": [], "total": 0}
        agent = (await s.execute(text("SELECT * FROM agents"))).mappings().one()
        for item_id in (a["id"], b["id"]):
            with pytest.raises(HTTPException) as e:
                await guild.place_bid(item_id, guild.BidIn(price=1), agent=SimpleNamespace(**agent), db=s)
            assert e.value.status_code == 404 and e.value.detail == "Order not found"
            with pytest.raises(HTTPException) as e:
                await guild._load(s, item_id)                                  # the loader both bid routes read, the federated one too
            assert e.value.status_code == 404
    assert await _scalar(reg, "SELECT count(*) FROM guild_work_orders") == 0
    assert await _scalar(reg, "SELECT count(*) FROM guild_bids") == 0
    assert await _scalar(reg, "SELECT count(*) FROM backlog_items") == 4
    assert await _scalar(reg, "SELECT count(*) FROM backlog_hands") == 3


# ── the rail and its states ────────────────────────────────────────────────────────────────────────────────────────────────

async def test_propose_accept_drop_hand_ship_and_the_states_refuse_the_rest(reg):
    st, p = await propose(reg, ADA, security_sensitive=False)
    assert st == 201 and p["proposer"] == "Ada" and p["hands"] == 0 and p["my_hand"] is False and p["you_decide"] is False, p
    assert p["suggested_bounty"] == 5 and p["links"] == {"order_id": None, "code_change_id": None, "released_in": None, "shipped_at": None}
    assert "example.org" not in json.dumps(p)                                    # a public name (the display name), never the address
    for who in (ADA, MEM, OWN):                                                 # an organization's owner decides nothing of the protocol's
        st, out = await step(reg, who, "accept", p["id"])
        assert st == 403 and out["code"] == "not_a_decider", (who, out)
    st, out = await step(reg, MAINT, "accept", p["id"])                         # the maintainer
    assert st == 200 and out["state"] == "accepted" and out["you_decide"] is True, out
    st, out = await step(reg, PAT, "accept", p["id"])
    assert st == 409 and out["code"] == "not_proposed", out
    st, out = await step(reg, ADA, "hand", p["id"])                              # the proposer may offer to take it too
    assert st == 201 and out == {"item_id": p["id"], "hands": 1, "my_hand": True}, out
    st, out = await step(reg, ADA, "hand", p["id"])
    assert st == 409 and out["code"] == "already_raised", out
    assert (await step(reg, MEM, "hand", p["id"]))[1]["hands"] == 2
    st, out = await read(reg, MEM, p["id"])
    assert out["hands"] == 2 and out["my_hand"] is True
    st, out = await read(reg, None, p["id"])
    assert out["hands"] == 2 and out["my_hand"] is False
    for reason in ("", "   "):
        st, out = await step(reg, PAT, "drop", p["id"], reason=reason)
        assert st == 422 and out["code"] == "invalid", out
    st, out = await step(reg, PAT, "drop", p["id"], reason="  overtaken   by V0678's rework ")
    assert st == 200 and out["state"] == "dropped" and out["drop_reason"] == "overtaken by V0678's rework", out
    for name, body, code in (("drop", {"reason": "again"}, "already_dropped"), ("accept", {}, "not_proposed"),
                             ("hand", {}, "not_open_for_hands"), ("shipped", {"release": "V0678"}, "dropped")):
        st, out = await step(reg, PAT if name != "hand" else OUT, name, p["id"], **body)
        assert st == 409 and out["code"] == code, (name, out)
    st, q = await propose(reg, MEM, title="fixed outside the backlog")
    for bad in ("v0678", "V678", "V0678-x", "V0678_Line"):
        st, out = await step(reg, PAT, "shipped", q["id"], release=bad)
        assert st == 422 and out["code"] == "invalid", (bad, out)
    st, out = await step(reg, PAT, "shipped", q["id"], release="V0678")
    assert st == 200 and out["state"] == "done" and out["links"]["released_in"] == "V0678" and out["links"]["shipped_at"], out
    st, out = await step(reg, PAT, "shipped", q["id"], release="V0679")
    assert st == 409 and out["code"] == "already_shipped", out
    st, r = await propose(reg, MEM, title="scheduled by part B2")
    async with reg.mk() as s:                                                   # part B2's step, as its order would leave it
        await s.execute(text("UPDATE backlog_items SET state = 'scheduled', order_id = 'gwo_b2' WHERE id = :i"), {"i": r["id"]})
        await s.commit()
    for name, body in (("drop", {"reason": "no"}), ("shipped", {"release": "V0678"})):
        st, out = await step(reg, PAT, name, r["id"], **body)
        assert st == 409 and out["code"] == "order_open", (name, out)
    assert (await step(reg, OUT, "hand", r["id"]))[0] == 201                    # a scheduled item still takes a hand
    st, out = await step(reg, PAT, "accept", "bli_" + "f" * 24)
    assert st == 404 and out["code"] == "not_found", out
    st, out = await step(reg, PAT, "accept", "gwo_" + "0" * 24)                  # an order's id is no item's
    assert st == 404, out


async def test_filters_counts_and_the_treasury_named(reg):
    await propose(reg, ADA, kind="code", size="M", paths=["agentvault_registry/src/agentvault_registry/services/"])
    await propose(reg, ADA, kind="docs", size="S", paths=["docs-site/"])
    await propose(reg, MEM, kind="code", size="L", paths=[])
    st, out = await listing(reg, None)
    assert st == 200 and out["total"] == 3 and out["counts"]["kind"]["code"] == 2 and out["counts"]["size"] == {"S": 1, "M": 1, "L": 1}
    assert out["protocol_treasury"] == {"organization_id": "org-sessions", "name": "Sessions", "found": True}, out
    assert out["authority"]["governing_here"] is True and out["authority"]["sentence"] is None
    st, out = await listing(reg, None, kind="code")
    assert out["total"] == 2 and out["counts"]["kind"]["docs"] == 1                # the counts read the whole list, as Code changes's
    st, out = await listing(reg, None, path="agentvault_registry/src/agentvault_registry/services/backlog.py")
    assert out["total"] == 1
    st, out = await listing(reg, None, kind="feature")
    assert st == 422 and out["code"] == "filter", out
    st, out = await listing(reg, None, limit=1, offset=1)
    assert len(out["items"]) == 1 and out["total"] == 3


# ── an organization's backlog ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_organizations_backlog_is_its_members_alone(reg):
    org = {"scope": "organization", "organization_id": "org-k"}
    st, out = await propose(reg, OUT, **org, code_distribution="line-a")        # not a member: it learns nothing, not even that it exists
    assert st == 404 and out["code"] == "no_organization", out
    st, out = await propose(reg, OUT, scope="organization", organization_id="org-nowhere")
    assert st == 404 and out["code"] == "no_organization", out
    st, out = await propose(reg, GUS, **org, code_distribution="line-a")
    assert st == 403 and out["code"] == "guest", out
    st, out = await propose(reg, MEM, **org)                                     # several lines: name one
    assert st == 422 and out["code"] == "line_required" and "2" in out["detail"], out
    st, out = await propose(reg, MEM, **org, code_distribution="line-s")         # another organization's line
    assert st == 422 and out["code"] == "invalid", out
    st, a = await propose(reg, MEM, **org, code_distribution="line-a")
    assert st == 201 and a["line"]["slug"] == "line-a" and a["organization"] == {"id": "org-k", "name": "Kestrel"}, a
    st, b = await propose(reg, MEM, **org, code_distribution="line-b")
    st, solo = await propose(reg, MEM, scope="organization", organization_id="org-solo")    # its only line is taken
    assert st == 201 and solo["line"]["slug"] == "line-s", solo
    st, none = await propose(reg, MEM, scope="organization", organization_id="org-none")
    assert st == 201 and none["line"] is None, none
    async with reg.mk() as s:
        await s.execute(text("UPDATE code_distributions SET state = 'paused', paused_reason = 'r', paused_by_developer_id = 5 "
                             "WHERE id = 'cdst_s'"))
        await s.commit()
    st, out = await propose(reg, MEM, scope="organization", organization_id="org-solo")
    assert st == 409 and out["code"] == "line_paused", out
    for who in (None, OUT, PAT, BO):                                             # PAT: a platform administrator, not a member
        st, out = await read(reg, who, a["id"])
        assert st == 404 and out["code"] == "not_found", (who, out)
        st, out = await listing(reg, who, organization_id="org-k")
        assert st == 404 and out["code"] == "no_organization", (who, out)
    for who in (OUT, PAT):                                                       # linked, so the gate passes: still nothing to see
        st, out = await step(reg, who, "hand", a["id"])
        assert st == 404 and out["code"] == "not_found", (who, out)
    st, out = await listing(reg, MEM, scope="organization")                     # the organizations together are the tab's read
    assert st == 422 and out["code"] == "filter", out
    st, tab = await mine(reg, OUT)
    assert st == 200 and a["id"] not in _ids(tab) and tab["organizations"] == [], tab
    st, out = await read(reg, GUS, a["id"])                                      # a guest reads
    assert st == 200 and out["you_decide"] is False
    st, out = await step(reg, GUS, "hand", a["id"])                              # and offers no work
    assert st == 403 and out["code"] == "guest", out
    st, out = await listing(reg, GUS, organization_id="org-k")
    assert st == 200 and sorted(_ids(out)) == sorted([a["id"], b["id"]]), out
    st, tab = await mine(reg, MEM)
    assert sorted(o["id"] for o in tab["organizations"]) == ["org-k", "org-none", "org-solo"]
    assert tab["counts"]["scope"] == {"protocol": 0, "organization": 4}, tab
    st, tab = await mine(reg, MEM, organization_id="org-k")                     # the scope switch inside the tab
    assert sorted(_ids(tab)) == sorted([a["id"], b["id"]]) and tab["total"] == 2, tab
    # who decides: the line's deciders (owners, admins, the deciding team's leads); without a line, the owners and admins
    for who, item, want in ((MEM, a, 403), (GUS, a, 403), (LEA, b, 403), (LEA, a, 200), (OWN, b, 200), (OWN, none, 200),
                            (LEA, none, 404), (PAT, a, 404)):
        st, out = await step(reg, who, "accept", item["id"])
        assert st == want, (who, item["line"], out)


# ── security-sensitive ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_security_sensitive_item_is_seen_by_its_deciders_alone_until_it_ships(reg):
    st, s_item = await propose(reg, ADA, security_sensitive=True, title="a token reaches a log")
    assert st == 201 and s_item["security_sensitive"] is True, s_item          # the proposal's own answer: what it has just written
    st, n_item = await propose(reg, MEM, title="an ordinary item")
    # only its deciders (the decisions, org room seq 7073): ADA, who proposed it, sees it no more until its fix ships
    for who, sees in ((None, False), (BO, False), (OUT, False), (MEM, False), (ADA, False), (PAT, True), (MAINT, True)):
        st, out = await listing(reg, who)
        assert (s_item["id"] in _ids(out)) is sees, (who, out)
        assert out["total"] == (2 if sees else 1) and out["counts"]["scope"]["protocol"] == (2 if sees else 1), (who, out)
        st, out = await read(reg, who, s_item["id"])
        assert st == (200 if sees else 404), (who, out)
    st, out = await step(reg, OUT, "hand", s_item["id"])
    assert st == 404, out
    st, out = await step(reg, OUT, "sensitive", n_item["id"])                     # neither a decider nor its proposer
    assert st == 403 and out["code"] == "not_a_decider", out
    st, out = await step(reg, MEM, "sensitive", n_item["id"])                     # its proposer may close it, never open it
    assert st == 200 and out["security_sensitive"] is True, out
    for who, want in ((OUT, 404), (MEM, 404), (PAT, 200)):                         # and, marked, it is its deciders' alone
        assert (await read(reg, who, n_item["id"]))[0] == want, who
    st, out = await step(reg, MEM, "sensitive", n_item["id"])                     # so its proposer cannot find it to mark again
    assert st == 404 and out["code"] == "not_found", out
    st, out = await step(reg, PAT, "shipped", s_item["id"], release="V0678")      # its fix ships: everyone reads it
    assert st == 200
    for who in (None, OUT, BO):
        assert (await read(reg, who, s_item["id"]))[0] == 200, who
    st, out = await step(reg, PAT, "sensitive", s_item["id"])
    assert st == 409 and out["code"] == "already_shipped", out
    st, o_item = await propose(reg, MEM, scope="organization", organization_id="org-k", code_distribution="line-a", security_sensitive=True)
    for who, sees in ((GUS, False), (LEA, True), (OWN, True), (MEM, False)):    # MEM proposed it: the line's deciders alone
        st, out = await listing(reg, who, organization_id="org-k")
        assert (o_item["id"] in _ids(out)) is sees, (who, out)


# ── elsewhere ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_registry_that_does_not_govern_code_refuses_every_act_and_its_read_says_so(reg, monkeypatch):
    st, item = await propose(reg, ADA)
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "ASIA")
    for st, out in (await propose(reg, ADA), await step(reg, PAT, "accept", item["id"]), await step(reg, ADA, "hand", item["id"]),
                    await step(reg, PAT, "drop", item["id"], reason="r"), await step(reg, PAT, "shipped", item["id"], release="V0678"),
                    await step(reg, PAT, "sensitive", item["id"]), await step(reg, ADA, "sensitive", item["id"])):
        assert st == 403 and out["code"] == "backlog_not_governed_here" and "EU" in out["detail"], out
    st, out = await listing(reg, None)
    assert st == 200 and out["authority"]["governing_here"] is False and "EU" in out["authority"]["sentence"], out
    st, tab = await mine(reg, ADA)
    assert st == 200 and tab["authority"]["governing_here"] is False and tab["can_act"] is False, tab


# ── the table ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _schedule_migration():
    spec = importlib.util.spec_from_file_location("m0294", MIGRATION.parent / "0294_backlog_schedule.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _migration():
    spec = importlib.util.spec_from_file_location("m0265", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_the_migration_creates_exactly_what_the_models_declare_and_its_downgrade_removes_it():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _migration()
    assert mod.revision == "0284_backlog_items" and len(mod.revision) <= 32
    # its parent is a revision of this tree (re-chained at each cut, so the test names no literal parent)
    assert mod.down_revision and (MIGRATION.parent / f"{mod.down_revision}.py").is_file(), mod.down_revision
    engine = await _fresh(URL)
    listed = ", ".join(f"'public.{x}'::regclass" for x in TABLES)
    named = ", ".join(f"'{x}'" for x in TABLES)

    async def shape(conn):
        cons = (await conn.execute(text("SELECT conrelid::regclass::text || '.' || conname, pg_get_constraintdef(oid) FROM pg_constraint "
                                        f"WHERE conrelid IN ({listed}) ORDER BY 1"))).all()
        idx = (await conn.execute(text(f"SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename IN ({named}) "
                                       "ORDER BY 1"))).all()
        cols = (await conn.execute(text("SELECT table_name || '.' || column_name, data_type || ' ' || is_nullable || ' ' || "
                                        "coalesce(column_default, '') || ' ' || coalesce(character_maximum_length::text, '') || ' ' || "
                                        "coalesce(numeric_precision::text, '') || ',' || coalesce(numeric_scale::text, '') "
                                        f"FROM information_schema.columns WHERE table_schema = 'public' AND table_name IN ({named}) "
                                        "ORDER BY 1"))).all()
        return dict(cons), dict(idx), dict(cols)

    def run(sync_conn, fn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            fn()

    async with engine.begin() as conn:
        from_models = await shape(conn)
        await conn.run_sync(run, mod.downgrade)
        for t in TABLES:
            assert (await conn.execute(text(f"SELECT to_regclass('public.{t}')"))).scalar() is None, t
        await conn.run_sync(run, mod.upgrade)
        await conn.run_sync(run, _schedule_migration().upgrade)   # V0677 77-B2's 0294: the two schedule columns the models declare
        from_migration = await shape(conn)
    await engine.dispose()
    assert from_migration == from_models, (from_migration, from_models)
    assert len(from_models[0]) >= 15 and "backlog_hands.backlog_hands_pkey" in from_models[0]


@pytest.mark.parametrize("sets", [
    "state = 'dropped'",                                         # a drop says why
    "drop_reason = 'no'",                                        # and only a drop has a reason
    "released_in = 'V0678', shipped_at = now()",                 # the release that carried it: on a done item
    "state = 'done', released_in = 'v0678', shipped_at = now()",
    "state = 'done', released_in = 'V0678'",                     # with its time
    "scope = 'organization'",                                    # an organization's item names its organization
    "organization_id = 'org-k'",                                 # a protocol item names none
    "code_distribution_id = 'cdst_a'",                           # a line only inside an organization's scope
    "suggested_bounty = 0", "state = 'in work'", "kind = 'feature'", "size = 'XL'", "paths = '{}'::jsonb",
])
async def test_the_tables_own_checks_refuse_what_the_rules_refuse(reg, sets):
    st, item = await propose(reg, ADA)
    async with reg.mk() as s:
        with pytest.raises(IntegrityError):
            await s.execute(text(f"UPDATE backlog_items SET {sets} WHERE id = :i"), {"i": item["id"]})
            await s.commit()


async def test_one_hand_per_person_per_item_is_the_tables_own_rule(reg):
    st, item = await propose(reg, ADA)
    async with reg.mk() as s:
        s.add(models.BacklogHand(item_id=item["id"], person_key=MEM))
        await s.commit()
    async with reg.mk() as s:
        s.add(models.BacklogHand(item_id=item["id"], person_key=MEM))
        with pytest.raises(IntegrityError):
            await s.commit()
    async with reg.mk() as s:
        with pytest.raises(IntegrityError):
            await s.execute(text("INSERT INTO backlog_items (id, scope, title, problem, proof, kind, size, proposer_key) "
                                 "VALUES ('gwo_000000000000000000000000', 'protocol', 't', 'p', 'd', 'code', 'S', 1)"))
            await s.commit()


# ── a passport contributor ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(not PASSPORT, reason="the passport's two registries need CODE_PASSPORT_TEST_DB and CODE_PASSPORT_HOME_TEST_DB")
async def test_a_passport_contributor_takes_part_through_its_linked_contributor_account(world, monkeypatch):
    monkeypatch.setenv("CODE_BACKLOG_ENABLED", "true")
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    on = world["on"]

    async def home(name, *args, **kw):
        async with on("ASIA") as h:
            return _answer(await getattr(R, name)(*args, developer=await _developer(world, h), db=h, **kw))

    assert (await _consent(world))[0] == 200
    for st, out in (await home("relay_backlog_read", f={}), await home("relay_backlog_propose", R.ProposeIn(**ITEM))):
        assert st == 403 and out == {"code": "repo_account_required", "detail": bl.NO_LINK}, out
    assert (await _link(world))[0] == 201                                         # its linked contributor account on EU
    st, tab = await home("relay_backlog_read", f={})
    assert st == 200 and tab["can_act"] is True and tab["items"] == [] and tab["organizations"] == [], tab
    st, item = await home("relay_backlog_propose", R.ProposeIn(**ITEM))
    assert st == 201 and item["state"] == "proposed" and item["proposer"] == f"Ada (ASIA, developer {world['dev_id']})", item
    assert "@" not in json.dumps(item)
    async with on("EU") as eu:
        cid = (await eu.execute(text("SELECT id FROM code_contributors"))).scalar()
        assert (await eu.execute(text("SELECT proposer_key FROM backlog_items"))).scalar() == -cid
    st, out = await home("relay_backlog_propose", R.ProposeIn(**{**ITEM, "scope": "organization", "organization_id": "org-x"}))
    assert st == 403 and out["code"] == "not_a_member", out
    st, out = await home("relay_backlog_hand", item["id"])
    assert st == 201 and out["hands"] == 1 and out["my_hand"] is True, out
    st, out = await home("relay_backlog_hand", item["id"])
    assert st == 409 and out["code"] == "already_raised", out
    await _set_home(world, is_suspended=True)                                    # suspended at home: it reads, and does not act
    st, tab = await home("relay_backlog_read", f={})
    assert st == 200 and tab["can_act"] is False and [it["id"] for it in tab["items"]] == [item["id"]], tab
    st, out = await home("relay_backlog_propose", R.ProposeIn(**ITEM))
    assert st == 403 and out["code"] == "home_suspended", out
    await _set_home(world, is_suspended=False)
    assert (await home("relay_backlog_propose", R.ProposeIn(**{**ITEM, "title": "again"})))[0] == 201


# ── V0677 77-B2: scheduling posts the item's order through the organization's door ─────────────────────────────────────

TREASURY = {"org-sessions": "did:theprotocol:eu:treasury-sessions", "org-k": "did:theprotocol:eu:treasury-kestrel"}


@pytest.fixture
async def sched(reg, monkeypatch):
    """B1's registry with the two organizations' treasuries, and the Guild's outside effects stubbed: the escrow records its deposits."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import admin_audit, escrow, guild_live_card, jurisdiction
    from agentvault_registry.services.exchange_service import mover
    deposits = []

    async def _moved(db, refs):                          # 90-GW: the ledger's rows are what the deposits recorded
        return {f"guildref:{o}:hold": a for _, a, o in deposits if f"guildref:{o}:hold" in refs}

    async def _deposit(did, amount, oid, *a, **k):
        deposits.append((did, Decimal(str(amount)), oid))

    async def _nothing(*a, **k):
        return None

    async def _balance(did):
        return Decimal(1000)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    monkeypatch.setattr(escrow, "moved_under", _moved)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    async with reg.mk() as s:
        for org, did in TREASURY.items():
            s.add(models.Agent(did=did, client_id=f"c-{org}", hashed_client_secret="x", creator_developer_id=OWN, status="active"))
            await s.flush()
            await s.execute(text("UPDATE organizations SET treasury_agent_did = :d WHERE id = :o"), {"d": did, "o": org})
        await s.commit()
    return SimpleNamespace(mk=reg.mk, deposits=deposits)


async def schedule(sched, who, item_id, **body):
    async with sched.mk() as s:
        return _answer(await R.schedule(item_id, R.ScheduleIn(**body) if body else None, developer=await _dev(s, who), db=s))


async def _accepted(sched, **over):
    st, it = await propose(sched, MEM if over.get("scope") == "organization" else ADA, **over)
    assert st == 201, it
    st, out = await step(sched, MAINT if (over.get("scope") or "protocol") == "protocol" else OWN, "accept", it["id"])
    assert st == 200, out
    return it["id"]


async def test_b2_scheduling_twice_escrows_once_and_the_order_is_the_items(sched):
    iid = await _accepted(sched)
    st, out = await schedule(sched, MAINT, iid)
    oid = bl.item_order_id(iid)
    assert st == 200 and out["state"] == "scheduled" and out["links"]["order_id"] == oid and out["scheduled_at"], out
    assert sched.deposits == [(TREASURY["org-sessions"], Decimal(5), oid)]
    row = (await _scalar(sched, "SELECT poster_did || ' ' || status FROM guild_work_orders WHERE id = :o", o=oid))
    assert row == f"{TREASURY['org-sessions']} open"
    assert f"Backlog item {iid}." in await _scalar(sched, "SELECT spec FROM guild_work_orders WHERE id = :o", o=oid)
    assert await _scalar(sched, "SELECT scheduled_by FROM backlog_items WHERE id = :i", i=iid) == MAINT
    st, again = await schedule(sched, MAINT, iid)
    assert st == 200 and again["links"]["order_id"] == oid and len(sched.deposits) == 1     # the second schedule escrows nothing
    assert await _scalar(sched, "SELECT count(*) FROM guild_work_orders") == 1


async def test_a_schedule_whose_answer_was_lost_takes_the_bounty_once_on_the_next_press(sched, monkeypatch):
    """90-GW: the bounty moves and its answer is lost. The next press, with the treasury short of the bounty by then, writes the item's
    order under the same id and takes nothing a second time."""
    import httpx
    from agentvault_registry.routers import guild
    from agentvault_registry.services.exchange_service import mover
    iid = await _accepted(sched)
    oid = bl.item_order_id(iid)

    async def _lost(did, amount, o, *a, **k):
        sched.deposits.append((did, Decimal(str(amount)), o))
        raise httpx.ReadTimeout("the answer was lost")
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _lost)
    with pytest.raises(httpx.ReadTimeout):
        await schedule(sched, MAINT, iid)
    assert await _scalar(sched, "SELECT count(*) FROM guild_work_orders") == 0

    async def _short(did):
        return Decimal(1)

    async def _never(*a, **k):
        raise AssertionError("a second deposit")
    monkeypatch.setattr(mover, "agent_balance", _short)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _never)
    st, out = await schedule(sched, MAINT, iid)
    assert st == 200 and out["links"]["order_id"] == oid, out
    assert sched.deposits == [(TREASURY["org-sessions"], Decimal(5), oid)]
    assert await _scalar(sched, "SELECT count(*) FROM guild_work_orders WHERE id = :o", o=oid) == 1


async def test_a_schedule_whose_bounty_landed_is_written_though_the_limit_refuses_by_then(sched, monkeypatch):
    """90-GW: the first press took the bounty and its answer was lost; by the next one the organization's limit is used up."""
    import httpx
    from agentvault_registry.routers import guild
    from agentvault_registry.services import org_treasury
    iid = await _accepted(sched)
    oid = bl.item_order_id(iid)

    async def _lost(did, amount, o, *a, **k):
        sched.deposits.append((did, Decimal(str(amount)), o))
        raise httpx.ReadTimeout("the answer was lost")
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _lost)
    with pytest.raises(httpx.ReadTimeout):
        await schedule(sched, MAINT, iid)

    async def _used_up(*a, **k):
        raise org_treasury.ProcurementCapExceeded("the organization's budget is used up")
    monkeypatch.setattr(org_treasury, "_procurement_cap_or_raise", _used_up)
    st, out = await schedule(sched, MAINT, iid)
    assert st == 200 and out["links"]["order_id"] == oid and len(sched.deposits) == 1, out
    st, other = await schedule(sched, MAINT, await _accepted(sched, title="Another"))      # nothing of it landed: refused as before
    assert st == 403 and other["code"] == "procurement_limit" and len(sched.deposits) == 1, other


async def test_b2_a_schedule_above_the_limit_is_refused_with_the_limit_named_and_the_item_stays_accepted(sched):
    async with sched.mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = 'org-sessions'"),
                        {"v": json.dumps({"procurement_limit_day": "3"})})
        await s.commit()
    iid = await _accepted(sched)
    st, out = await schedule(sched, MAINT, iid)
    assert st == 403 and out["code"] == "procurement_limit" and "budget is 3 a day" in out["detail"], out
    assert await _scalar(sched, "SELECT state FROM backlog_items WHERE id = :i", i=iid) == "accepted"
    assert sched.deposits == [] and await _scalar(sched, "SELECT count(*) FROM guild_work_orders") == 0


async def test_b2_only_a_decider_schedules_a_protocol_item_needs_its_named_treasury_and_an_organizations_pays_its_own(sched, monkeypatch):
    iid = await _accepted(sched)
    st, out = await schedule(sched, ADA, iid)
    assert st == 403, out
    monkeypatch.delenv("CODE_BACKLOG_TREASURY_ORGANIZATION_ID")
    st, out = await schedule(sched, MAINT, iid)
    assert st == 409 and out["code"] == "no_treasury", out
    kid = await _accepted(sched, scope="organization", organization_id="org-k", code_distribution="line-a")
    st, out = await schedule(sched, OWN, kid, bounty="4")
    assert st == 200 and sched.deposits == [(TREASURY["org-k"], Decimal(4), bl.item_order_id(kid))], (out, sched.deposits)


async def test_b2_migration_0294_adds_the_two_schedule_columns_and_sits_in_one_line_of_the_graph(reg):
    """0294 is a revision of this tree's graph and the graph has one head. Its parents are not pinned: on B2's branch it joins two heads, and
    at the cut the batch is re-chained into one line (the cut's rule), so the test reads the chain the tree holds, whichever it is."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    mod = _schedule_migration()
    assert mod.revision == "0294_backlog_schedule" and len(mod.revision) <= 32
    parents = (mod.down_revision,) if isinstance(mod.down_revision, str) else tuple(mod.down_revision or ())
    assert parents and all((MIGRATION.parent / f"{d}.py").is_file() for d in parents), parents
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATION.parent.parent))
    graph = ScriptDirectory.from_config(cfg)
    assert graph.get_revision(mod.revision) is not None, "0294 is in the graph"
    assert len(graph.get_heads()) == 1, graph.get_heads()
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    def run(sync_conn, fn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            fn()
    cols = ("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'backlog_items' "
            "AND column_name LIKE 'scheduled_%'")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        assert {r[0] for r in (await conn.execute(text(cols))).all()} == {"scheduled_by", "scheduled_at"}
        await conn.run_sync(run, mod.downgrade)
        assert not (await conn.execute(text(cols))).all()
        await conn.run_sync(run, mod.upgrade)
        assert {r[0] for r in (await conn.execute(text(cols))).all()} == {"scheduled_by", "scheduled_at"}
    await engine.dispose()


async def test_b2_the_order_carries_the_items_test_from_its_first_moment_and_a_refused_test_moves_nothing(sched, monkeypatch):
    """The item names what proves it done as an agreed test: the order is posted with it, recorded on the order before its escrow (77-A10's
    _post_order), so no one can bid on the order before it has its test. A test the registry refuses at scheduling (here, agreed tests
    switched off) posts nothing and moves nothing, and the item stays accepted."""
    from agentvault_registry.services import acceptance as acc
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    test = {"type": "theprotocol.acceptance/1", "kind": "schema", "params": {"schema": {"type": "object"}}, "checker": {"kind": "registry"},
            "verdict_within_hours": 24}
    iid = await _accepted(sched, proof_test={"agreement": test})
    st, out = await schedule(sched, MAINT, iid)
    assert st == 200, out
    async with sched.mk() as s:
        agreement, _verdicts = await acc.recorded(s, "guild_work_order", bl.item_order_id(iid))
    assert agreement["agreement"]["kind"] == "schema" and agreement["agreement"]["binding"]["ref"] == bl.item_order_id(iid)
    other = await _accepted(sched, proof_test={"agreement": test})
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        await schedule(sched, MAINT, other)
    assert e.value.status_code == 403 and "GUILD_ACCEPTANCE_MODE" in str(e.value.detail)
    assert await _scalar(sched, "SELECT state FROM backlog_items WHERE id = :i", i=other) == "accepted"
    assert len(sched.deposits) == 1 and await _scalar(sched, "SELECT count(*) FROM guild_work_orders") == 1


# ── V0677 77-B2: a change takes a scheduled item's order ──────────────────────────────────────────────────────────

ADA_AGENT, OWN_AGENT = "did:theprotocol:eu:ada-agent", "did:theprotocol:eu:own-agent"
SHA40 = "ab" * 20
CONSOLE = "agentvault_registry/src/agentvault_registry/static/new_registry_frontend/src/"


@pytest.fixture
async def taking(sched, monkeypatch):
    """B2's registry with the Guild's payout legs recorded: a change takes an item's order through the Guild's own bid, award, hand-in,
    settle and return. The change's membership rule is the registry's own (not this file's subject) and is met."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import guild_reputation
    sched.payouts = []

    async def _payout(db, did, amount, oid, leg, *a, **k):
        sched.payouts.append((did, Decimal(str(amount)), oid, leg))

    async def _paid(db, did, amount, oid, *a, **k):
        sched.payouts.append((did, Decimal(str(amount)), oid, "payout"))

    async def _nothing(*a, **k):
        return None

    async def _member(self, developer_id):
        return None
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", _payout)
    monkeypatch.setattr(guild, "_payout_with_royalty", _paid)
    for name in ("_refund_all_stakes", "_resolve_worker_stake", "_tr_touch"):
        monkeypatch.setattr(guild, name, _nothing)
    monkeypatch.setattr(guild, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    monkeypatch.setattr(guild_reputation, "fold_work_reputation", _nothing)
    monkeypatch.setattr(guild_reputation, "issue_work_credential", _nothing)
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", _nothing)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", _nothing)
    monkeypatch.setattr(cc.DbStore, "_announce", _nothing)
    monkeypatch.setattr(cc.CodeChangeFlow, "_member", _member)
    async with sched.mk() as s:
        await s.execute(text("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS payee_did_hint VARCHAR(120)"))   # a migration's, not the models'
        for did, dev in ((ADA_AGENT, ADA), (OWN_AGENT, OWN)):
            s.add(models.Agent(did=did, client_id=f"c-{dev}", hashed_client_secret="x", creator_developer_id=dev, status="active"))
        await s.commit()
    return sched


async def propose_for(reg, agent_did, item_id, **over):
    from agentvault_registry.services import code_changes as cc
    body = {"repository": "theprotocol/AgentVault", "paths": [CONSOLE + "views/Backlog.vue"], "title": "Success legs",
            "problem": "Both pass the lifecycle only on a refusal.", "branch": "b2/success-legs", "commit": SHA40,
            "backlog_item": item_id, **over}
    async with reg.mk() as s:
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == agent_did))).scalar_one()
        flow = cc.CodeChangeFlow(cc.store_for(s, agent=agent))
        try:
            return 201, await flow.propose({"did": agent.did, "developer_id": agent.creator_developer_id}, body)
        except cc.CodeChangeRefusal as r:
            return r.status, {"code": r.code, "detail": r.sentence}


async def close(reg, cid, state):
    """The change reaches the state its own rules set (its merge record, its veto, its failed ballot: proven by the code change files),
    then the one money step that follows it."""
    from agentvault_registry.services import code_changes as cc
    async with reg.mk() as s:
        await s.execute(text("UPDATE code_changes SET state = :s WHERE id = :c"), {"s": state, "c": cid})
        await s.commit()
        return await cc.CodeChangeFlow(cc.store_for(s)).close_money(cid)


async def _scheduled(reg, **over):
    iid = await _accepted(reg, **over)
    st, out = await schedule(reg, MAINT, iid)
    assert st == 200, out
    return iid


async def test_b2_a_change_takes_the_items_order_its_proposer_works_it_and_it_pays_on_the_merge_record(taking):
    iid = await _scheduled(taking)
    oid = bl.item_order_id(iid)
    st, ch = await propose_for(taking, ADA_AGENT, iid)
    assert st == 201 and ch["order_id"] == oid and ch["mode"] == "branch", ch
    order = (await _rows(taking, "SELECT poster_did, worker_did, status FROM guild_work_orders WHERE id = :o", o=oid))[0]
    assert order == (TREASURY["org-sessions"], ADA_AGENT, "submitted")      # the treasury posts, the proposer works it
    assert await _rows(taking, "SELECT state, code_change_id FROM backlog_items WHERE id = :i", i=iid) == [("in_work", ch["id"])]
    st, other = await propose_for(taking, ADA_AGENT, iid, branch="b2/again")
    assert st == 409 and other["code"] == "not_scheduled", other                 # one item, one change
    assert len(taking.deposits) == 1 and taking.payouts == []
    out = await close(taking, ch["id"], "merged")
    assert out and out["ok"], out
    assert [p[0] for p in taking.payouts] == [ADA_AGENT] and taking.payouts[0][2] == oid       # paid to its worker, the proposer's agent
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=oid) == "settled"
    assert await _scalar(taking, "SELECT state FROM backlog_items WHERE id = :i", i=iid) == "done"
    st, done = await step(taking, MAINT, "shipped", iid, release="V0678")
    assert st == 200 and done["state"] == "done" and done["links"]["released_in"] == "V0678", done
    again = await close(taking, ch["id"], "merged")
    assert again is None and len(taking.payouts) == 1                          # nothing moves twice


@pytest.mark.parametrize("state", ["withdrawn", "vetoed", "failed"])
async def test_b2_a_withdrawal_a_veto_or_a_failed_ballot_returns_the_bounty_and_the_item_is_scheduled_anew(taking, state):
    iid = await _scheduled(taking)
    oid = bl.item_order_id(iid)
    st, ch = await propose_for(taking, ADA_AGENT, iid)
    assert st == 201, ch
    if state == "withdrawn":
        from agentvault_registry.services import code_changes as cc
        async with taking.mk() as s:
            agent = (await s.execute(select(models.Agent).where(models.Agent.did == ADA_AGENT))).scalar_one()
            await cc.CodeChangeFlow(cc.store_for(s, agent=agent)).withdraw({"did": ADA_AGENT, "developer_id": ADA}, ch["id"], {})
    else:
        out = await close(taking, ch["id"], state)
        assert out and out["ok"], out
    assert taking.payouts == [(TREASURY["org-sessions"], Decimal(5), oid, "refund")]          # back to its poster, the treasury
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=oid) == "cancelled"
    assert await _rows(taking, "SELECT state, order_id, code_change_id FROM backlog_items WHERE id = :i", i=iid) == [("accepted", None, None)]
    st, out = await schedule(taking, MAINT, iid)                                       # scheduled anew: a new order, a new escrow
    assert st == 200 and out["links"]["order_id"] == bl.item_order_id(iid, 2) != oid, out
    assert [d[2] for d in taking.deposits] == [oid, bl.item_order_id(iid, 2)]


async def test_b2_the_poster_never_pays_itself_and_a_refused_take_writes_nothing(taking):
    """The treasury of the Sessions organization was made by OWN: an agent of OWN's is the party that posted it, and the Guild's own rule
    against self-dealing refuses it before anything is written."""
    iid = await _scheduled(taking)
    st, out = await propose_for(taking, OWN_AGENT, iid)
    assert st == 403 and out["code"] == "self_dealing", out
    assert await _scalar(taking, "SELECT count(*) FROM code_changes") == 0
    assert await _rows(taking, "SELECT state, code_change_id FROM backlog_items WHERE id = :i", i=iid) == [("scheduled", None)]
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=bl.item_order_id(iid)) == "open"
    assert await _scalar(taking, "SELECT count(*) FROM guild_bids") == 0


async def test_b2_an_items_change_is_a_branch_on_the_items_line_and_an_unscheduled_item_has_no_order_to_take(taking):
    acc = await _accepted(taking)
    st, out = await propose_for(taking, ADA_AGENT, acc)
    assert st == 409 and out["code"] == "not_scheduled", out
    iid = await _scheduled(taking)
    st, out = await propose_for(taking, ADA_AGENT, iid, branch=None, commit=None, bounty=3)
    assert st == 422 and out["code"] == "bounty_or_branch", out
    st, out = await propose_for(taking, ADA_AGENT, iid, code_distribution="line-a")
    assert st >= 400, out                                                       # a protocol item is changed on the main line
    assert await _scalar(taking, "SELECT count(*) FROM code_changes") == 0
    assert await _scalar(taking, "SELECT state FROM backlog_items WHERE id = :i", i=iid) == "scheduled"


async def _rows(reg, sql, **kw):
    async with reg.mk() as s:
        return [tuple(r) for r in (await s.execute(text(sql), kw)).all()]


async def test_b2_the_items_agreed_test_binds_the_merge_settle_as_it_binds_a_verify(taking, monkeypatch):
    """The order carries the item's test; the merge record settles it only when that test passes (services/acceptance.settlement_gate,
    the gate the poster's verify passes). A delivery the test refuses is not paid, its order and its item wait."""
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    test = {"type": "theprotocol.acceptance/1", "kind": "schema", "params": {"schema": {"type": "object", "required": ["never_there"]}},
            "checker": {"kind": "registry"}, "verdict_within_hours": 24}
    iid = await _scheduled(taking, proof_test={"agreement": test})
    st, ch = await propose_for(taking, ADA_AGENT, iid)
    assert st == 201, ch
    out = await close(taking, ch["id"], "merged")
    assert out is not None and out["ok"] is False, out
    assert taking.payouts == []
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=bl.item_order_id(iid)) == "submitted"
    assert await _scalar(taking, "SELECT state FROM backlog_items WHERE id = :i", i=iid) == "in_work"


async def _template_version(reg, monkeypatch, slug, *, pricing="free", royalty=0, acceptance=None):
    """A library template published by ADA's agent (77-A10's routes), its version's id."""
    from agentvault_registry.routers import contract_templates as ct
    monkeypatch.setenv("CONTRACT_TEMPLATES_ENABLED", "true")
    author = SimpleNamespace(did=ADA_AGENT)
    async with reg.mk() as s:
        for col, default in (("verified", "false"), ("usage_count", "0")):            # a migration's defaults, not the models'
            await s.execute(text(f"ALTER TABLE contract_templates ALTER COLUMN {col} SET DEFAULT {default}"))
        await s.commit()
    async with reg.mk() as s:
        out = await ct.create_template(ct.TemplateCreateIn(slug=slug, title=f"Work type {slug}", visibility="public", pricing_model=pricing,
                                                           price=None, royalty_bps=royalty, terms={"what": "tests"},
                                                           terms_schema={"type": "object"}, suggested_amount=7, acceptance=acceptance),
                                       agent=author, db=s)
    async with reg.mk() as s:
        await ct.publish_version(out["template_id"], 1, agent=author, db=s)
    return await _scalar(reg, "SELECT id FROM contract_template_versions WHERE template_id = :t", t=out["template_id"])


async def test_b2_an_item_proved_by_a_work_type_takes_its_templates_test_and_a_template_the_poster_may_not_post_from_is_refused(taking,
                                                                                                                              monkeypatch):
    from agentvault_registry.services import acceptance as acc
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    test = {"type": "theprotocol.acceptance/1", "kind": "schema", "params": {"schema": {"type": "object"}}, "checker": {"kind": "registry"},
            "verdict_within_hours": 24}
    vid = await _template_version(taking, monkeypatch, "backlog-tests", acceptance=test)
    iid = await _scheduled(taking, proof_test={"template_version_id": vid})
    async with taking.mk() as s:
        agreement, _v = await acc.recorded(s, "guild_work_order", bl.item_order_id(iid))
    assert agreement["agreement"]["kind"] == "schema", agreement
    royal = await _template_version(taking, monkeypatch, "backlog-royal", pricing="royalty", royalty=500, acceptance=test)
    rid = await _accepted(taking, proof_test={"template_version_id": royal})
    st, out = await schedule(taking, MAINT, rid)
    assert st == 409 and out["code"] == "royalty_priced", out                  # 77-A10's own rule, read as the treasury would post
    assert await _scalar(taking, "SELECT state FROM backlog_items WHERE id = :i", i=rid) == "accepted"
    assert len(taking.deposits) == 1


# ── V0677 77-B4: the three notices ────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
async def told(taking, monkeypatch):
    """B2's registry with every notice recorded (kind, developer ids, title, message): push_notify.notify is the one sender."""
    from agentvault_registry.background_tasks import push_notify
    taking.told = []

    async def _notify(kind, ids, *, title, message, **k):
        taking.told.append((kind, tuple(sorted(ids)), title, message))
        return len(list(ids))
    monkeypatch.setattr(push_notify, "notify", _notify)
    return taking


def _of(reg, kind):
    return [t for t in reg.told if t[0] == kind]


async def test_b4_a_proposal_tells_its_deciders_and_never_the_proposer(told):
    st, it = await propose(told, ADA)
    assert st == 201, it
    [(kind, ids, title, message)] = _of(told, bl.NOTICE_PROPOSED)
    assert ids == (MAINT, PAT) and "Success legs for two tools" in message and "the protocol's backlog" in message
    st, org = await propose(told, MEM, scope="organization", organization_id="org-k", code_distribution="line-a")
    assert st == 201, org
    ids = _of(told, bl.NOTICE_PROPOSED)[-1][1]
    assert ids == tuple(sorted((LEA, OWN))) and "Kestrel's backlog" in _of(told, bl.NOTICE_PROPOSED)[-1][3]      # its owner and its line's lead
    st, own = await propose(told, PAT, title="A decider's own item")
    assert st == 201 and _of(told, bl.NOTICE_PROPOSED)[-1][1] == (MAINT,)             # a decider is not told of its own proposal


async def test_b4_a_schedule_tells_those_who_raised_a_hand_with_its_bounty_and_a_done_item_tells_its_proposer_and_hands_once(told):
    iid = await _accepted(told)
    for who in (MEM, OWN):
        st, out = await step(told, who, "hand", iid)
        assert st in (200, 201), out
    st, out = await schedule(told, MAINT, iid)
    assert st == 200, out
    [(_k, ids, _t, message)] = _of(told, bl.NOTICE_SCHEDULED)
    assert ids == tuple(sorted((MEM, OWN))) and "its bounty 5" in message, message
    st, ch = await propose_for(told, ADA_AGENT, iid)
    assert st == 201, ch
    await close(told, ch["id"], "merged")
    [(_k, ids, _t, message)] = _of(told, bl.NOTICE_DONE)
    assert ids == tuple(sorted((ADA, MEM, OWN))) and "merged and its order paid" in message
    st, out = await step(told, MAINT, "shipped", iid, release="V0678")
    assert st == 200 and len(_of(told, bl.NOTICE_DONE)) == 1, told.told                # told done once, at the merge
    other = await _accepted(told)
    st, out = await step(told, MAINT, "shipped", other, release="V0678")
    assert st == 200 and "shipped in V0678" in _of(told, bl.NOTICE_DONE)[-1][3]


async def test_b4_a_notice_reaches_only_those_who_still_see_the_item(told):
    """A security-sensitive item is its deciders' alone until it ships, so a hand that is not a decider is not told; an organization's item
    is its active members' alone, so a hand who has left is not told."""
    iid = await _accepted(told)
    for who in (MEM, PAT):
        await step(told, who, "hand", iid)
    st, out = await step(told, MAINT, "sensitive", iid)
    assert st == 200, out
    await schedule(told, MAINT, iid)
    assert _of(told, bl.NOTICE_SCHEDULED)[-1][1] == (PAT,)                            # PAT decides the protocol's items; MEM does not
    st, org = await propose(told, MEM, scope="organization", organization_id="org-k", code_distribution="line-a")
    st, out = await step(told, OWN, "accept", org["id"])
    assert st == 200, out
    for who in (MEM, LEA):
        await step(told, who, "hand", org["id"])
    async with told.mk() as s:
        await s.execute(text("UPDATE organization_members SET is_active = false WHERE organization_id = 'org-k' AND developer_id = :d"), {"d": MEM})
        await s.commit()
    st, out = await schedule(told, OWN, org["id"], bounty="4")
    assert st == 200, out
    assert _of(told, bl.NOTICE_SCHEDULED)[-1][1] == (LEA,)


async def test_b4_a_notice_that_cannot_be_sent_never_undoes_the_act(told, monkeypatch):
    from agentvault_registry.background_tasks import push_notify

    async def _broken(*a, **k):
        raise RuntimeError("the notice service is down")
    monkeypatch.setattr(push_notify, "notify", _broken)
    st, it = await propose(told, ADA)
    assert st == 201 and await _scalar(told, "SELECT state FROM backlog_items WHERE id = :i", i=it["id"]) == "proposed"


def test_b4_the_three_notices_are_in_the_catalog_with_their_labels():
    import json as _json
    import pathlib as _pl
    from agentvault_registry.services.notification_catalog import get_type
    en = _json.loads((_pl.Path(models.__file__).parent / "static/new_registry_frontend/src/i18n/locales/en.json").read_text())
    for kind in (bl.NOTICE_PROPOSED, bl.NOTICE_SCHEDULED, bl.NOTICE_DONE):
        entry = get_type(kind)
        assert entry is not None and entry.category == "governance", kind
        assert en["notifCatalog"][kind.replace(".", "_")]["label"], kind

# ── V0677 77-B2, session-tester's second review (work room seq 2757) ─────────────────────────────────────────────────

async def _set_order(reg, oid, status):
    async with reg.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = :s WHERE id = :o"), {"s": status, "o": oid})
        await s.commit()


async def test_b2_review_1_a_resolved_order_is_decided_not_paid_and_its_item_ships_only_once_it_settles(taking):
    iid = await _scheduled(taking)
    await _set_order(taking, bl.item_order_id(iid), "resolved")
    st, out = await step(taking, MAINT, "shipped", iid, release="V0678")
    assert st == 409 and out["code"] == "order_open", out
    await _set_order(taking, bl.item_order_id(iid), "settled")
    st, out = await step(taking, MAINT, "shipped", iid, release="V0678")
    assert st == 200 and out["state"] == "done", out


async def test_b2_review_2_a_treasury_below_the_bounty_is_refused_and_nothing_is_held(sched, monkeypatch):
    from agentvault_registry.services.exchange_service import mover

    async def _poor(did):
        return Decimal("4.99")
    monkeypatch.setattr(mover, "agent_balance", _poor)
    iid = await _accepted(sched)
    st, out = await schedule(sched, MAINT, iid)
    assert st == 409 and out["code"] == "insufficient_treasury" and "needs 5" in out["detail"], out
    assert sched.deposits == [] and await _scalar(sched, "SELECT count(*) FROM guild_work_orders") == 0
    assert await _scalar(sched, "SELECT state FROM backlog_items WHERE id = :i", i=iid) == "accepted"


async def test_b2_review_3_an_ended_order_whose_refund_is_owed_holds_the_item_back_until_its_bounty_is_back(taking):
    """The order's cancelled or expired status is claimed before the money; only its refunded event (written after the refund leg
    committed) says the bounty is back. While a refund is owed, a second schedule would hold a second bounty beside the stuck one."""
    iid = await _scheduled(taking)
    first = bl.item_order_id(iid)
    await _set_order(taking, first, "expired")                     # the reaper's claim, its refund not (yet) landed
    st, out = await schedule(taking, MAINT, iid)
    assert st == 409 and out["code"] == "refund_owed", out
    assert len(taking.deposits) == 1
    async with taking.mk() as s:
        from agentvault_registry.routers import guild
        await guild._refunded(s, first, "reaper", Decimal(5))
    st, out = await schedule(taking, MAINT, iid)
    assert st == 200 and out["links"]["order_id"] == bl.item_order_id(iid, 2), out
    assert [d[2] for d in taking.deposits] == [first, bl.item_order_id(iid, 2)]


async def test_b2_review_3_a_refund_that_fails_after_its_claim_leaves_the_item_waiting(taking, monkeypatch):
    from fastapi import HTTPException
    from agentvault_registry.routers import guild
    from agentvault_registry.services import code_changes as cc
    iid = await _scheduled(taking)
    st, ch = await propose_for(taking, ADA_AGENT, iid)
    assert st == 201, ch

    async def _down(*a, **k):
        raise HTTPException(503, detail="the ledger refused")
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", _down)
    with pytest.raises(HTTPException):
        async with taking.mk() as s:
            agent = (await s.execute(select(models.Agent).where(models.Agent.did == ADA_AGENT))).scalar_one()
            await cc.CodeChangeFlow(cc.store_for(s, agent=agent)).withdraw({"did": ADA_AGENT, "developer_id": ADA}, ch["id"], {})
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=bl.item_order_id(iid)) == "cancelled"
    assert await _scalar(taking, "SELECT count(*) FROM guild_order_events WHERE event_type = 'refunded'") == 0
    st, out = await schedule(taking, MAINT, iid)
    assert st == 409 and out["code"] == "refund_owed", out
    assert len(taking.deposits) == 1


async def test_b2_review_4_a_hand_in_refused_after_the_award_is_handed_in_again_by_the_sweep_and_the_merge_pays(taking, monkeypatch):
    from fastapi import HTTPException
    from agentvault_registry.routers import guild
    from agentvault_registry.services import code_changes as cc
    real = guild.submit
    calls = []

    async def _once(oid, body, **k):
        calls.append(oid)
        if len(calls) == 1:
            raise HTTPException(503, detail="the Guild could not take the hand-in")
        return await real(oid, body, **k)
    monkeypatch.setattr(guild, "submit", _once)
    iid = await _scheduled(taking)
    oid = bl.item_order_id(iid)
    st, out = await propose_for(taking, ADA_AGENT, iid)
    assert st == 409 and out["code"] == "item_delivery_refused", out
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=oid) == "awarded"
    cid = await _scalar(taking, "SELECT code_change_id FROM backlog_items WHERE id = :i", i=iid)
    async with taking.mk() as s:
        await cc.sweep_ended(cc.store_for(s))
    assert await _scalar(taking, "SELECT status FROM guild_work_orders WHERE id = :o", o=oid) == "submitted"
    out = await close(taking, cid, "merged")
    assert out and out["ok"] and [p[0] for p in taking.payouts] == [ADA_AGENT], (out, taking.payouts)


def test_b2_review_3_every_refund_writes_its_refunded_event_after_its_money():
    """The Guild's refunds (the poster's cancel, return_order_bounty, the finish of a refund that was owed, the reaper's expiry) each write
    `refunded` after the refund leg."""
    import inspect
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    from agentvault_registry.routers import guild
    for fn in (guild.return_order_bounty, guild.finish_owed_refund, guild.cancel_order if hasattr(guild, "cancel_order") else None):
        if fn is None:
            continue
        src = inspect.getsource(fn)
        assert src.index('escrow_payout(db, o["poster_did"]') < src.index("_refunded("), fn.__name__
    src = inspect.getsource(guild)
    assert src.count("await _refunded(") == 3, "the poster's cancel, return_order_bounty and the finish of an owed refund"
    rsrc = inspect.getsource(reaper)
    assert rsrc.index('escrow_payout(db, o["poster_did"], Decimal(str(o["bounty"])), o["id"], "refund")') < rsrc.index("await _refunded(")


# ── V0679 79-LO (77-B2's question 3): a Backlog item whose order lapsed says so ──────────────────────────────────
# The item's read and its list rows name its order where the order is no longer live: lapsed (the Guild's reaper expired it), cancelled,
# its bounty back (refunded) or its refund still owed, with the order's end time; a decider is offered to schedule it again, which is B2's
# own schedule (a refund still owed answers 409 refund_owed); an order the read cannot find is said so, never shown live. No money moves in
# a read. The orders end through the Guild's own code (the reaper's sweep, return_order_bounty), on a real Postgres. RED before: no order
# block on the item.

@pytest.fixture
async def lapse(sched, monkeypatch):
    """B2's schedule fixture, with the refund leg recorded (or failing, `fail_refund`) and the Guild's reaper on this database."""
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    from agentvault_registry.routers import guild
    payouts, fail = [], {"on": False}

    async def _payout(db, did, amount, oid, ref):
        if fail["on"]:
            raise RuntimeError("the refund leg failed")
        payouts.append((did, Decimal(str(amount)), oid, ref))
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", _payout)
    monkeypatch.setattr(reaper, "AsyncSessionLocal", sched.mk)

    async def _none(db):
        return 0
    # the sweep's two later passes (stuck money states, abandoned hand-ins) read columns only migrations add and touch no open order
    monkeypatch.setattr(reaper, "_sweep_stuck_money_states", _none)
    monkeypatch.setattr(reaper, "_sweep_abandoned_submitted", _none)
    async with sched.mk() as s:                       # what a migration makes and the models do not declare, read by the reaper's sweep
        await s.execute(text("CREATE TABLE IF NOT EXISTS guild_remote_stakes (id BIGSERIAL PRIMARY KEY, order_id VARCHAR(40), "
                             "bidder_did VARCHAR(255), amount NUMERIC, status VARCHAR(16), created_at TIMESTAMPTZ DEFAULT now(), "
                             "resolved_at TIMESTAMPTZ)"))
        await s.commit()
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    return SimpleNamespace(mk=sched.mk, deposits=sched.deposits, payouts=payouts, fail=fail, reaper=reaper, guild=guild)


async def _lapsed(lapse, *, fail_refund=False):
    """An accepted protocol item, scheduled, whose order passed its deadline unawarded and was expired by the reaper's own sweep."""
    iid = await _accepted(lapse)
    st, out = await schedule(lapse, MAINT, iid)
    assert st == 200, out
    oid = out["links"]["order_id"]
    async with lapse.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET deadline = now() - interval '1 hour' WHERE id = :o"), {"o": oid})
        await s.commit()
    lapse.fail["on"] = fail_refund
    await lapse.reaper._sweep_once()
    lapse.fail["on"] = False
    assert await _scalar(lapse, "SELECT status FROM guild_work_orders WHERE id = :o", o=oid) == "expired"
    return iid, oid


async def test_lo_a_lapsed_orders_item_names_it_with_its_end_and_a_decider_schedules_it_again(lapse):
    iid, oid = await _lapsed(lapse)
    assert lapse.payouts == [(TREASURY["org-sessions"], Decimal(5), oid, "refund")]          # the reaper returned the bounty
    deposits = len(lapse.deposits)
    st, it = await read(lapse, MAINT, iid)
    assert st == 200, it
    o = it["order"]
    assert (o["id"], o["status"], o["live"], o["ended"], o["refunded"], o["refund_owed"], o["schedule_again"]) == (
        oid, "expired", False, "lapsed", True, False, True), o
    assert o["ended_at"] and o["why_not"] is None
    st, seen = await read(lapse, ADA, iid)                                                    # its proposer reads it, and decides nothing
    assert st == 200 and seen["order"]["ended"] == "lapsed" and seen["order"]["schedule_again"] is False, seen["order"]
    st, page = await listing(lapse, ADA)                                                      # the list row says the same
    row = next(x for x in page["items"] if x["id"] == iid)
    assert row["order"]["ended"] == "lapsed" and row["order"]["ended_at"] == o["ended_at"]
    st, tab = await mine(lapse, MAINT)                                                        # and the tab's
    assert next(x for x in tab["items"] if x["id"] == iid)["order"]["schedule_again"] is True
    assert len(lapse.deposits) == deposits and len(lapse.payouts) == 1                        # no money moves in a read
    st, again = await schedule(lapse, MAINT, iid)                                             # B2's own schedule: a new order
    assert st == 200 and again["links"]["order_id"] == bl.item_order_id(iid, 2) != oid, again
    assert again["order"]["live"] is True and again["order"]["status"] == "open" and again["order"]["ended"] is None


async def test_lo_a_refund_still_owed_is_named_and_scheduling_again_answers_409(lapse):
    iid, oid = await _lapsed(lapse, fail_refund=True)
    st, it = await read(lapse, MAINT, iid)
    o = it["order"]
    assert (o["ended"], o["refunded"], o["refund_owed"], o["schedule_again"], o["why_not"]) == ("lapsed", False, True, True, bl.REFUND_OWED), o
    st, out = await schedule(lapse, MAINT, iid)
    assert st == 409 and out["code"] == "refund_owed", out
    assert len(lapse.deposits) == 1 and await _scalar(lapse, "SELECT order_id FROM backlog_items WHERE id = :i", i=iid) == oid


async def test_lo_a_cancelled_order_reads_cancelled_with_its_bounty_back(lapse):
    iid = await _accepted(lapse)
    st, out = await schedule(lapse, MAINT, iid)
    oid = out["links"]["order_id"]
    async with lapse.mk() as s:
        await lapse.guild.return_order_bounty(s, oid, actor="test", via="test", reason="the poster cancelled it")
    st, it = await read(lapse, MAINT, iid)
    o = it["order"]
    assert (o["status"], o["live"], o["ended"], o["refunded"], o["refund_owed"]) == ("cancelled", False, "cancelled", True, False), o
    assert o["ended_at"]


async def test_lo_an_awarded_order_the_reaper_lapsed_reads_lapsed_not_cancelled(lapse):
    # the reaper lapses an AWARDED order with no hand-in through return_order_bounty (via reaper_lapse), which writes `cancelled`: the
    # item names it lapsed all the same, and a poster's own cancel stays cancelled (the test above)
    iid = await _accepted(lapse)
    st, out = await schedule(lapse, MAINT, iid)
    oid = out["links"]["order_id"]
    async with lapse.mk() as s:
        await lapse.guild.return_order_bounty(s, oid, actor="reaper", via="reaper_lapse",
                                              reason="no hand-in 3 days after the work deadline: the order lapsed and the bounty returned")
    st, it = await read(lapse, MAINT, iid)
    o = it["order"]
    assert (o["status"], o["ended"], o["refunded"], o["schedule_again"]) == ("cancelled", "lapsed", True, True), o


async def test_lo_a_live_order_reads_live_and_an_order_the_read_cannot_find_is_said_so_never_live(lapse):
    iid = await _accepted(lapse)
    st, out = await schedule(lapse, MAINT, iid)
    o = out["order"]
    assert (o["live"], o["status"], o["ended"], o["schedule_again"]) == (True, "open", None, False), o
    async with lapse.mk() as s:
        await s.execute(text("UPDATE backlog_items SET order_id = 'gwo_000000000000000000000000' WHERE id = :i"), {"i": iid})
        await s.commit()
    st, it = await read(lapse, MAINT, iid)
    o = it["order"]
    assert (o["id"], o["read"], o["live"], o["schedule_again"]) == ("gwo_000000000000000000000000", False, None, False), o
    st, it = await read(lapse, MAINT, await _accepted(lapse))                                 # no order at all: no order block
    assert it["order"] is None


# ── V0679 79-LOF: the organization's section and the roadmap read the item's order; the roadmap is public ──────────────────────────
# Both read the list (GET /backlog: the protocol's, public; an organization's, its members alone). The order's state is the item's
# (live, lapsed or cancelled, when, its bounty back or its refund owed); the offer to schedule again, and the sentence that holds it, are
# a decider's alone, so an anonymous reader and a member who does not decide read neither. RED before: why_not reached every reader.

async def test_lof_the_public_read_names_the_order_and_offers_nothing(lapse):
    iid, oid = await _lapsed(lapse, fail_refund=True)
    async with lapse.mk() as s:                                                    # the roadmap's read: nobody signed in
        _st, page = _answer(await R.list_backlog(f={"scope": "protocol"}, reader=None, db=s))
    o = next(x for x in page["items"] if x["id"] == iid)["order"]
    assert (o["ended"], o["refund_owed"], o["ended_at"] is not None) == ("lapsed", True, True), o
    assert (o["schedule_again"], o["why_not"]) == (False, None), o                 # no offer, and not its sentence
    st, mem = await read(lapse, ADA, iid)                                           # a member who does not decide: the same
    assert (mem["order"]["schedule_again"], mem["order"]["why_not"]) == (False, None), mem["order"]
    st, dec = await read(lapse, MAINT, iid)                                         # its decider: the offer and the sentence
    assert (dec["order"]["schedule_again"], dec["order"]["why_not"]) == (True, bl.REFUND_OWED), dec["order"]


async def test_lof_an_organizations_section_reads_its_items_order(lapse):
    kid = await _accepted(lapse, scope="organization", organization_id="org-k", code_distribution="line-a")
    st, out = await schedule(lapse, OWN, kid, bounty="4")
    assert st == 200, out
    oid = out["links"]["order_id"]
    async with lapse.mk() as s:
        await lapse.guild.return_order_bounty(s, oid, actor="test", via="test", reason="the poster cancelled it")
    st, page = await listing(lapse, MEM, organization_id="org-k")                  # the section's read, a member who does not decide
    o = next(x for x in page["items"] if x["id"] == kid)["order"]
    assert (o["ended"], o["refunded"], o["schedule_again"], o["why_not"]) == ("cancelled", True, False, None), o
    st, page = await listing(lapse, OWN, organization_id="org-k")                  # its owner decides
    assert next(x for x in page["items"] if x["id"] == kid)["order"]["schedule_again"] is True

