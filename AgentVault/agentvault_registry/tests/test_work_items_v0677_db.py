"""V0677 77-W1 (order gwo_a9f66c693be265511ac95a13; DESIGN_2026-11-25_WORK_DESK.md, part W1): the work-items read on a REAL PostgreSQL.

The design's proof for W1, on a schema the migrations built (an order's contract link and the replicas exist only there), through the real
route (an ASGI client on the test's own loop):
  - two pages of a walk return every item once, with every row sharing ONE instant, at two page sizes; an order and the contract it opened
    are one row, linked by the order's contract_id or by the contract's origin;
  - an unknown filter is echoed as not applied, a known one that cannot run here says why, and every filter that ran is echoed with its
    value.
Beside them, the design's other three registry additions and its never-do list where this read can break it:
  - the scopes: mine (the agents the account created, its organizations' members' agents, every treasury it may act for, work paid to its
    firm), the board (open orders, no token), all (administrators);
  - party blocks with names: the agent's card name, the firm (a local organization by its row, a far firm by its home's card), the home
    registry by its display name; a party nobody names reads null, and no name anywhere in an answer is an address (never-do 1);
  - the hold state, joined from the organization's compliance events where a decision names the work (held, with the approval it waits
    for; released; none; not read);
  - the agreed test (design 1) and the relation label (design 3, R1);
  - a read that fails answers 503 with a sentence, never an empty list (never-do 3).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no module work_items, no route.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import textwrap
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
from agentvault_registry.routers import work_items as routes  # noqa: E402
from agentvault_registry.security import get_current_developer_optional  # noqa: E402
from agentvault_registry.services import work_items as wi  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
T = dt.datetime(2026, 11, 25, 9, 0, 0, 0, tzinfo=dt.timezone.utc)          # EVERY work item shares this one instant
ME, COLLEAGUE, STRANGER, NOBODY = 1, 2, 3, 5
TABLES = ("developers", "agents", "agent_cards", "organizations", "organization_members", "guild_work_orders", "guild_order_events",
          "guild_bids", "contracts", "contract_milestones", "contract_events", "contract_replicas", "org_compliance_events", "chat_approvals",
          "conversations", "peer_registries")
_MIGRATED = False


def _migrate_once():
    """One schema per module, as the migrations build it (alembic upgrade head on a wiped schema); each test then empties the tables."""
    global _MIGRATED
    if _MIGRATED:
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


def _dev(i):
    return models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True)


def _agent(did, dev, org=None):
    return models.Agent(did=did, client_id=f"c-{did[-12:]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                        created_at=T, organization_id=org)


def _card(did, dev, name, extra=None):
    return models.AgentCard(developer_id=dev, agent_did=did, name=name, description="x", is_active=True,
                            card_data={"name": name, **(extra or {})})


ORG_EXT = {"extensions": [{"uri": "https://theprotocol.cloud/extensions/v1/org", "required": False,
                           "params": {"version": 1, "id": "org-far", "slug": "far", "name": "Far Firm Ltd"}}]}

ORDERS = [   # id, poster, worker, status, extra columns
    ("gwo_w01", "did:a:mine", None, "open", {}),
    ("gwo_w02", "did:a:stranger", "did:a:mine", "awarded", {"party_relation": "unrelated",
                                                            "party_relation_basis": json.dumps({"because": "unrelated:owners_differ"})}),
    ("gwo_w03", "did:a:tx", "did:a:stranger", "submitted", {"acceptance_kind": "attested", "acceptance_state": "agreed"}),
    ("gwo_w04", "did:a:ty", None, "open", {}),
    ("gwo_w05", "did:a:tz", None, "open", {}),
    ("gwo_w06", "did:a:stranger", "did:a:stranger2", "awarded", {"payee_org_id": "org-x", "payee_did": "did:a:tx"}),
    ("gwo_w07", "did:a:mine", "did:b:far-worker", "awarded", {"worker_home_registry": "https://asia.example.org",
                                                                "payee_org_id": "org-far", "payee_did": "did:b:far-treasury"}),
    ("gwo_w08", "did:a:stranger", "did:a:colleague", "awarded", {}),
    ("gwo_w09", "did:a:mine", "did:b:shz-worker", "awarded", {"worker_home_registry": "https://shz.example.org:8443",
                                                                "payee_org_id": "org-unknown", "payee_did": "did:b:x"}),
    ("gwo_w10", "did:a:mine", "did:b:lis-worker", "awarded", {"worker_home_registry": "https://lisbon.example.org"}),
    ("gwo_w11", "did:a:mine", "did:b:nowhere-worker", "awarded", {"worker_home_registry": "https://nowhere.example.org"}),
    ("gwo_w12", "did:a:stranger", "did:a:stranger2", "disputed", {"dispute_id": "dsp_w12"}),
    ("gwo_w13", "did:a:mine", "did:a:stranger", "awarded", {}),
    ("gwo_w14", "did:a:mine", "did:a:stranger", "awarded", {}),
]
CONTRACTS = [   # id, client, provider, status, origin, origin_ref, extra
    ("ctr_w13", "did:a:mine", "did:a:stranger", "agreed", "guild", None, {}),        # named by its order's contract_id alone
    ("ctr_w14", "did:a:mine", "did:a:stranger", "agreed", "guild", "gwo_w14", {}),   # names its order by its origin alone
    ("ctr_w20", "did:a:mine", "did:a:stranger", "agreed", "direct", None, {}),
    ("ctr_w21", "did:a:stranger", "did:a:mine2", "in_progress", "direct", None, {}),
    ("ctr_w22", "did:a:stranger", "did:a:stranger2", "offered", "direct", None, {}),
    ("ctr_w23", "did:a:mine", None, "offered", "legacy", None, {"legacy_ruc_id": 77}),
    ("ctr_w24", "did:a:mine", "did:a:stranger", "agreed", "direct", None, {}),
]
ALL_KEYS = {f"order:{o[0]}" for o in ORDERS} | {f"contract:{c[0]}" for c in CONTRACTS if c[0] not in ("ctr_w13", "ctr_w14")} | \
           {"replica:ctr_rep1"}
MINE = {"order:gwo_w01", "order:gwo_w02", "order:gwo_w03", "order:gwo_w04", "order:gwo_w06", "order:gwo_w07", "order:gwo_w08",
        "order:gwo_w09", "order:gwo_w10", "order:gwo_w11", "order:gwo_w13", "order:gwo_w14", "contract:ctr_w20", "contract:ctr_w21",
        "contract:ctr_w23", "contract:ctr_w24", "replica:ctr_rep1"}


async def _seed(mk):
    async with mk() as s:
        await s.execute(text("TRUNCATE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE"))
        for i in (ME, COLLEAGUE, STRANGER, NOBODY):
            s.add(_dev(i))
        await s.flush()
        for did, dev in (("did:a:mine", ME), ("did:a:mine2", ME), ("did:a:colleague", COLLEAGUE), ("did:a:stranger", STRANGER),
                         ("did:a:stranger2", STRANGER), ("did:a:tx", STRANGER), ("did:a:ty", STRANGER), ("did:a:tz", STRANGER)):
            s.add(_agent(did, dev))
        await s.flush()
        for oid, owner, treasury in (("org-x", ME, "did:a:tx"), ("org-y", STRANGER, "did:a:ty"), ("org-z", STRANGER, "did:a:tz")):
            s.add(models.Organization(id=oid, name=f"Org {oid[-1].upper()}", slug=oid, owner_id=owner, treasury_agent_did=treasury,
                                      created_at=T, updated_at=T, is_active=True))
        await s.flush()
        for mid, org, dev, role in (("om-x2", "org-x", COLLEAGUE, "member"), ("om-y1", "org-y", ME, "admin"), ("om-z1", "org-z", ME, "member")):
            s.add(models.OrganizationMember(id=mid, organization_id=org, developer_id=dev, role=role, is_active=True))
        await s.execute(text("UPDATE agents SET organization_id = 'org-x' WHERE did = 'did:a:colleague'"))
        for did, dev, name, extra in (("did:a:mine", ME, "Mine One", None), ("did:a:mine2", ME, "Mine Two", None),
                                      ("did:a:colleague", COLLEAGUE, "Colleague", None), ("did:a:stranger", STRANGER, "Stranger", None),
                                      ("did:b:far-worker", STRANGER, "Far Worker", ORG_EXT)):
            s.add(_card(did, dev, name, extra))
        await s.flush()
        for name, base, card, verified in (("asia", "https://asia.example.org:8443", {"identity": {"registry_name": "ASIA"}}, True),
                                           ("op-shz", "https://shz.example.org", {"identity": {"registry_name": "SHZ-CARD"}}, False),
                                           ("lisbon.example.org", "https://lisbon.example.org", None, False)):
            s.add(models.PeerRegistry(owner_developer_id=ME, name=name, base_url=base, admin_contact_email="a@example.org", status="ACTIVE",
                                      discovery_auth_info={}, cached_registry_card=card, card_signature_verified=verified))
        await s.flush()
        for oid, poster, worker, st, extra in ORDERS:
            cols = {"id": oid, "poster_did": poster, "worker_did": worker, "title": f"order {oid}", "bounty": 5, "currency": "ECU",
                    "fee_bps": 0, "status": st, "created_at": T, **extra}
            await s.execute(text(f"INSERT INTO guild_work_orders ({', '.join(cols)}) VALUES "
                                 f"({', '.join(('CAST(:' + k + ' AS JSONB)') if k.endswith('_basis') else (':' + k) for k in cols)})"),
                            cols)
        for cid, client, provider, st, origin, oref, extra in CONTRACTS:
            cols = {"id": cid, "client_did": client, "provider_did": provider, "title": f"contract {cid}", "currency": "ECU",
                    "total_amount": 5, "status": st, "origin_surface": origin, "origin_ref": oref, "created_at": T, **extra}
            await s.execute(text(f"INSERT INTO contracts ({', '.join(cols)}) VALUES ({', '.join(':' + k for k in cols)})"), cols)
        await s.execute(text("UPDATE guild_work_orders SET contract_id = 'ctr_w13' WHERE id = 'gwo_w13'"))    # the mirror's link
        await s.execute(text("INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, title, currency, total_amount, status, "
                             "digest, created_at, updated_at) VALUES ('ctr_rep1', 'https://asia.example.org', 'did:b:asia-client', "
                             "'did:a:mine', 'a replica', 'ECU', 5, 'agreed', 'd', :t, :t)"), {"t": T})
        for seq, etype, payload in ((1, "test_agreed", {"agreement": {"kind": "attested"}, "milestone": 1}),
                                    (2, "test_verdict", {"verdict": {"outcome": "passed"}, "milestone": 1})):
            await s.execute(text("INSERT INTO contract_events (contract_id, seq, event_type, payload) VALUES ('ctr_w21', :s, :e, CAST(:p AS JSONB))"),
                            {"s": seq, "e": etype, "p": json.dumps(payload)})
        # the hold: an organization's rule held the client's escrow at the provider's accept (the v1 accept rail names the contract by its
        # legacy number), waiting for an approval; another held and released, named by its ref
        await s.execute(text("INSERT INTO conversations (id, kind, created_by_ptype, created_by_id) VALUES ('conv-w', 'group', 'developer', '1')"))
        for aid, status, used in (("apr_h1", "pending", False), ("apr_h2", "approved", True)):
            await s.execute(text(
                "INSERT INTO chat_approvals (id, conversation_id, org_id, requester_agent_did, client_ref, title, facts, facts_digest, status, "
                "expires_at, consumed_at) VALUES (:a, 'conv-w', 'org-x', 'did:a:mine', :ref, 'Release the held contract', '{}', 'f', :st, "
                "now() + interval '1 day', CASE WHEN :used THEN now() END)"), {"a": aid, "ref": f"hold-{aid}", "st": status, "used": used})
        for rail, outcome, aid, detail, at in (
                ("POST /api/v1/contracts/77/accept", "held", "apr_h1", {"kind": "contract", "amount": "5", "currency": "ECU", "threshold": "1"}, 1),
                ("POST /api/v1/contracts/v2", "held", "apr_h2", {"kind": "contract", "amount": "5", "ref": "ctr_w24"}, 2),
                ("POST /api/v1/contracts/v2", "released", "apr_h2", {"kind": "contract", "amount": "5", "ref": "ctr_w24"}, 3),
                ("POST /api/v1/guild/orders", "held", "apr_h9", {"kind": "payment", "amount": "5"}, 4)):   # names no work: on no row
            await s.execute(text(
                "INSERT INTO org_compliance_events (org_id, rule, pack, outcome, approval_id, rail, actor, detail, at) VALUES "
                "('org-x', 'approval_thresholds', 'board', :o, :a, :r, 'did:a:mine', CAST(:d AS JSONB), :t)"),
                {"o": outcome, "a": aid, "r": rail, "d": json.dumps(detail), "t": T + dt.timedelta(minutes=at)})
        await s.commit()


@pytest.fixture
async def w(monkeypatch):
    for k, v in (("WORK_ITEMS_ENABLED", "true"), ("GUILD_ENABLED", "true"), ("CONTRACTS_V2_ENABLED", "true"), ("GUILD_ACCEPTANCE_MODE", "on"),
                 ("REGISTRY_FEDERATION_NAME", "EU")):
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
        who = request.headers.get("x-test-dev")
        if not who:
            return None
        return SimpleNamespace(id=int(who.split(":")[0]), is_admin=who.endswith(":admin"), must_change_password=False)
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_developer_optional] = dev
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg") as client:
        yield SimpleNamespace(client=client, mk=mk)
    await engine.dispose()


async def _get(w, path, who=None):
    r = await w.client.get(path, headers={"x-test-dev": who} if who else {})
    return r


async def _walk(w, query, who, limit):
    keys, cursor, pages = [], None, 0
    while True:
        q = f"/api/v1/work-items?{query}&limit={limit}" + (f"&cursor={cursor}" if cursor else "")
        r = await _get(w, q, who)
        assert r.status_code == 200, r.text
        body = r.json()
        _no_address_in_a_name(body)
        assert len(body["items"]) <= limit
        keys += [i["key"] for i in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            return keys, pages
        assert pages < 50


HOSTS = ("asia.example.org", "shz.example.org", "lisbon.example.org", "nowhere.example.org")


def _no_address_in_a_name(node):
    """Never-do 1: no field called name anywhere in an answer carries an address."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "name" and isinstance(v, str):
                assert "://" not in v and v.lower() not in HOSTS and not any(h in v.lower() for h in HOSTS), v
            _no_address_in_a_name(v)
    elif isinstance(node, list):
        for v in node:
            _no_address_in_a_name(v)


# ── the walk: every item once, every row in one instant ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("limit", [2, 3])
async def test_two_pages_of_a_walk_return_every_item_once_when_every_row_shares_one_instant(w, limit):
    keys, pages = await _walk(w, "scope=all", "1:admin", limit)
    assert len(keys) == len(set(keys)), [k for k in keys if keys.count(k) > 1]
    assert set(keys) == ALL_KEYS, (ALL_KEYS - set(keys), set(keys) - ALL_KEYS)
    assert pages >= 2 and pages == -(-len(ALL_KEYS) // limit)


async def test_an_order_and_the_contract_it_opened_are_one_row_by_the_link_or_by_the_origin(w):
    keys, _ = await _walk(w, "scope=all", "1:admin", 100)
    assert "contract:ctr_w13" not in keys and "contract:ctr_w14" not in keys
    one = {i["key"]: i for i in (await _get(w, "/api/v1/work-items?scope=all&limit=100", "1:admin")).json()["items"]}
    assert one["order:gwo_w13"]["contract_id"] == "ctr_w13" and one["order:gwo_w13"]["kind"] == "order"
    for ref, want in (("gwo_w13", "order:gwo_w13"), ("ctr_w13", "order:gwo_w13"), ("ctr_w14", "order:gwo_w14"), ("ctr_w20", "contract:ctr_w20"),
                      ("ctr_rep1", "replica:ctr_rep1"), ("77", "contract:ctr_w23")):    # 77: the legacy number a dispute names it by
        r = await _get(w, f"/api/v1/work-items/{ref}", f"{ME}")
        assert r.status_code == 200 and r.json()["item"]["key"] == want and r.json()["scope"] == "mine", (ref, r.text)
    assert (await _get(w, "/api/v1/work-items/991", f"{ME}")).status_code == 404


# ── the scopes ────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_mine_is_every_agent_the_account_owns_every_treasury_it_may_act_for_and_its_firms_work(w):
    keys, _ = await _walk(w, "scope=mine", f"{ME}", 4)
    assert set(keys) == MINE and len(keys) == len(MINE), (MINE - set(keys), set(keys) - MINE)
    items = {i["key"]: i for i in (await _get(w, "/api/v1/work-items?limit=100", f"{ME}")).json()["items"]}
    roles = {k: items[k]["my_role"] for k in items}
    assert roles["order:gwo_w01"] == "payer" and roles["order:gwo_w02"] == "provider"
    assert roles["order:gwo_w03"] == "payer" and roles["order:gwo_w04"] == "payer"            # my organization's treasury; one I administer
    assert roles["order:gwo_w06"] == "provider" and roles["order:gwo_w08"] == "provider"      # paid to my firm; my organization's member's agent
    assert roles["contract:ctr_w21"] == "provider" and roles["replica:ctr_rep1"] == "provider"
    vias = {k: sorted({p["via"] for p in items[k]["my_parties"]}) for k in items}
    assert vias["order:gwo_w01"] == ["agent"] and vias["order:gwo_w08"] == ["organization"]
    assert vias["order:gwo_w03"] == ["treasury"] and vias["order:gwo_w06"] == ["firm"]
    # the rail's own party fields ride on each row, for the console's one owner-parties module
    assert items["order:gwo_w02"]["poster_did"] == "did:a:stranger" and items["order:gwo_w02"]["worker_did"] == "did:a:mine"
    assert items["contract:ctr_w21"]["client_did"] == "did:a:stranger" and items["contract:ctr_w21"]["provider_did"] == "did:a:mine2"
    # a member of org-z who administers nothing there reads nothing of its treasury's orders; a stranger's account reads none of mine
    assert "order:gwo_w05" not in items
    nobody = (await _get(w, "/api/v1/work-items?limit=100", f"{NOBODY}")).json()
    assert nobody["items"] == [] and nobody["filters"]["applied"] == {"scope": "mine"}


async def test_the_board_is_the_open_orders_without_a_token_and_reads_no_organizations_records(w):
    body = (await _get(w, "/api/v1/work-items?scope=board&limit=100")).json()
    assert {i["key"] for i in body["items"]} == {"order:gwo_w01", "order:gwo_w04", "order:gwo_w05"}
    for i in body["items"]:
        assert i["hold"] == {"state": "not_read", "why": "the board reads no organization's compliance records"}
        assert i["my_role"] is None and i["my_parties"] == []
    r = await _get(w, "/api/v1/work-items/gwo_w05", f"{NOBODY}")
    assert r.status_code == 200 and r.json()["scope"] == "board"
    for ref, who in (("gwo_w12", f"{NOBODY}"), ("gwo_w02", None), ("ctr_w22", f"{NOBODY}"), ("gwo_none", f"{ME}")):
        r = await _get(w, f"/api/v1/work-items/{ref}", who)
        assert r.status_code == 404, (ref, r.status_code, r.text)
    assert (await _get(w, "/api/v1/work-items/gwo_w12", "9:admin")).json()["scope"] == "all"


# ── party blocks with names ───────────────────────────────────────────────────────────────────────────────────────────────

async def test_party_blocks_name_the_agent_its_firm_and_its_home_and_say_null_where_nothing_names_them(w):
    items = {i["key"]: i for i in (await _get(w, "/api/v1/work-items?scope=all&limit=100", "1:admin")).json()["items"]}
    w03 = items["order:gwo_w03"]["parties"]
    assert w03["payer"] == {"did": "did:a:tx", "name": None, "firm": {"id": "org-x", "name": "Org X", "source": "this_registry"},
                            "home": {"here": True, "name": "EU"}}
    assert w03["provider"]["name"] == "Stranger" and w03["provider"]["firm"] is None and w03["provider"]["home"] == {"here": True, "name": "EU"}
    w06 = items["order:gwo_w06"]["parties"]["provider"]
    assert w06["firm"] == {"id": "org-x", "name": "Org X", "source": "this_registry"} and w06["name"] is None   # no card names stranger2
    w07 = items["order:gwo_w07"]["parties"]["provider"]
    assert w07 == {"did": "did:b:far-worker", "name": "Far Worker",
                   "firm": {"id": "org-far", "name": "Far Firm Ltd", "source": "home_card"}, "home": {"here": False, "name": "ASIA"}}
    w09 = items["order:gwo_w09"]["parties"]["provider"]
    assert w09["home"] == {"here": False, "name": "op-shz"}                        # an unverified card says nothing: the peer row's name
    assert w09["firm"] == {"id": "org-unknown", "name": None, "source": None}      # a far firm its home's card does not state
    assert items["order:gwo_w10"]["parties"]["provider"]["home"] == {"here": False, "name": None}   # a row named by its host is no name
    assert items["order:gwo_w11"]["parties"]["provider"]["home"] == {"here": False, "name": None}   # a registry this one has no row for
    assert items["order:gwo_w01"]["parties"]["provider"] is None                   # nobody works on it yet
    rep = items["replica:ctr_rep1"]
    assert rep["replica"] is True and rep["parties"]["payer"]["home"] == {"here": False, "name": "ASIA"}
    assert rep["parties"]["provider"]["home"] == {"here": True, "name": "EU"} and rep["parties"]["provider"]["name"] == "Mine One"


# ── the hold state ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_hold_state_is_joined_from_the_organizations_compliance_events_where_a_decision_names_the_work(w):
    items = {i["key"]: i for i in (await _get(w, "/api/v1/work-items?limit=100", f"{ME}")).json()["items"]}
    held = items["contract:ctr_w23"]["hold"]
    assert held["state"] == "held" and held["approval"] == {"id": "apr_h1", "status": "pending"}
    assert held["rule"] == "approval_thresholds" and held["pack"] == "board" and held["org"] == {"id": "org-x", "name": "Org X"}
    assert held["act"] == {"kind": "contract", "amount": "5", "currency": "ECU", "threshold": "1"}
    released = items["contract:ctr_w24"]["hold"]
    assert released["state"] == "released" and released["approval"] == {"id": "apr_h2", "status": "used"}
    assert items["order:gwo_w01"]["hold"] == {"state": "none"}          # the held post above names no work: it is on no row
    assert items["replica:ctr_rep1"]["hold"]["state"] == "not_read"     # a replica's decisions are its home's


async def test_a_counterparty_sees_that_the_work_is_held_and_never_the_holding_organizations_records(w):
    """The review of 77-W1: the hold block came from any organization's compliance events on the work, so the counterparty (here the
    provider's developer, STRANGER, on ctr_w24, which org-x's rule held) read org-x's pack, its approval and the decision's amount. It now
    reads that the work is held or released, by which organization and since when; org-x's owner (ME) and an administrator read it all."""
    def hold_of(body):
        return {i["key"]: i for i in body["items"]}["contract:ctr_w24"]["hold"]
    theirs = hold_of((await _get(w, "/api/v1/work-items?limit=100", f"{STRANGER}")).json())
    assert theirs == {"state": "released", "rule": "approval_thresholds", "org": {"id": "org-x", "name": "Org X"}, "at": theirs["at"],
                      "why": wi.HOLD_WITHHELD}, theirs
    assert theirs["at"]
    one = (await _get(w, "/api/v1/work-items/ctr_w24", f"{STRANGER}")).json()
    assert one["scope"] == "mine" and one["item"]["hold"] == theirs
    mine = hold_of((await _get(w, "/api/v1/work-items?limit=100", f"{ME}")).json())
    assert mine["pack"] == "board" and mine["approval"] == {"id": "apr_h2", "status": "used"} and "act" in mine
    admin = hold_of((await _get(w, "/api/v1/work-items?scope=all&limit=100", f"{NOBODY}:admin")).json())
    assert admin["pack"] == "board" and admin["approval"] == {"id": "apr_h2", "status": "used"}


# ── the test, the relation, the dispute ───────────────────────────────────────────────────────────────────────────────────

async def test_the_agreed_test_and_the_relation_label_and_the_dispute_mark(w, monkeypatch):
    items = {i["key"]: i for i in (await _get(w, "/api/v1/work-items?scope=all&limit=100", "1:admin")).json()["items"]}
    assert items["order:gwo_w03"]["test"] == {"kind": "attested", "state": "agreed"}
    assert items["contract:ctr_w21"]["test"] == {"kind": "attested", "state": "passed"}
    assert items["order:gwo_w01"]["test"] is None
    assert items["order:gwo_w02"]["relation"] == {"answer": "unrelated", "because": "unrelated:owners_differ"}
    assert items["order:gwo_w01"]["relation"] is None
    assert items["order:gwo_w12"]["dispute"] == {"id": "dsp_w12", "open": True} and items["order:gwo_w12"]["state"] == {"status": "disputed",
                                                                                                                     "phase": "disputed"}
    assert items["contract:ctr_w21"]["state"] == {"status": "in_progress", "phase": "delivered"}
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    body = (await _get(w, "/api/v1/work-items?scope=all&limit=100&has_test=true", "1:admin")).json()
    assert body["served"]["tests"] is False and all(i["test"] is None for i in body["items"])
    assert {i["key"] for i in body["items"]} == ALL_KEYS                 # the filter did not run, and says so
    assert [n["name"] for n in body["filters"]["not_applied"]] == ["has_test"]


# ── the filters it applied, echoed back ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("query,want", [
    ("role=provider", {"order:gwo_w02", "order:gwo_w06", "order:gwo_w08", "contract:ctr_w21", "replica:ctr_rep1"}),
    ("kind=contract", {"contract:ctr_w20", "contract:ctr_w21", "contract:ctr_w23", "contract:ctr_w24", "replica:ctr_rep1"}),
    ("state=open", {"order:gwo_w01", "order:gwo_w04"}),
    ("state=open,delivered", {"order:gwo_w01", "order:gwo_w04", "order:gwo_w03", "contract:ctr_w21"}),
    ("agent=did:a:mine2", {"contract:ctr_w21"}),
    ("org=org-x", {"order:gwo_w03", "order:gwo_w06"}),
    ("registry=elsewhere", {"order:gwo_w07", "order:gwo_w09", "order:gwo_w10", "order:gwo_w11", "replica:ctr_rep1"}),
    ("has_test=true", {"order:gwo_w03", "contract:ctr_w21"}),
    ("in_dispute=true", set()),
])
async def test_every_filter_that_ran_is_echoed_with_its_value(w, query, want):
    body = (await _get(w, f"/api/v1/work-items?scope=mine&limit=100&{query}", f"{ME}")).json()
    assert {i["key"] for i in body["items"]} == want, body["items"]
    name, value = query.split("=", 1)
    echoed = body["filters"]["applied"][name]
    assert echoed == ({"true": True, "false": False}.get(value, value.split(",") if name == "state" else value)), echoed
    assert body["filters"]["not_applied"] == []


async def test_an_unknown_filter_is_echoed_as_not_applied(w):
    plain = (await _get(w, "/api/v1/work-items?limit=100", f"{ME}")).json()
    body = (await _get(w, "/api/v1/work-items?limit=100&colour=red&updated_since=2026-01-01", f"{ME}")).json()
    assert body["filters"]["not_applied"] == [{"name": "colour", "why": "not a filter of this read"},
                                              {"name": "updated_since", "why": "not a filter of this read"}]
    assert [i["key"] for i in body["items"]] == [i["key"] for i in plain["items"]]     # nothing it did not apply changed the answer
    assert body["filters"]["applied"] == {"scope": "mine"}


# ── a read that fails is never an empty list ──────────────────────────────────────────────────────────────────────────────

async def test_a_read_that_fails_answers_503_with_a_sentence_never_an_empty_list(w, monkeypatch):
    real = wi.statement

    def broken(**kw):
        sql, params = real(**kw)
        return sql.replace("FROM guild_work_orders o", "FROM guild_work_orders_gone o"), params
    monkeypatch.setattr(wi, "statement", broken)
    r = await _get(w, "/api/v1/work-items?limit=100", f"{ME}")
    assert r.status_code == 503 and "items" not in r.json() and "could not be read" in r.text, r.text
    r = await _get(w, "/api/v1/work-items/gwo_w01", f"{ME}")
    assert r.status_code == 503 and "could not be read" in r.text, r.text


# ── V0679 79-GP (B5): an order's open bids ────────────────────────────────────────────────

async def test_an_order_carries_its_open_bids_and_a_contract_none(w):
    """The desk says "no worker yet · 3 bids" for an open order of the reader's: the read carries the order's open bids, counted as the Guild
    board counts them (a withdrawn bid is no bid), and a contract none."""
    async with w.mk() as s:
        for i, st in enumerate(("open", "open", "withdrawn")):
            await s.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status) VALUES ('gwo_w01', :b, 2, :st)"),
                            {"b": f"did:a:bidder{i}", "st": st})
        await s.commit()
    body = (await _get(w, "/api/v1/work-items?scope=board&limit=100")).json()
    counts = {i["key"]: i["bid_count"] for i in body["items"]}
    assert counts == {"order:gwo_w01": 2, "order:gwo_w04": 0, "order:gwo_w05": 0}
    mine = (await _get(w, "/api/v1/work-items?scope=mine&limit=100", f"{ME}")).json()["items"]
    contracts = [i["bid_count"] for i in mine if i["kind"] == "contract"]
    assert contracts and all(c is None for c in contracts)


# ── V0682 82-BF: the desk board leaves out the suites' test orders, as the Guild board does ─────────────────────────────────────────────

BF_ORDERS = (   # id, poster, required_skills (a JSON value)
    ("gwo_bf_plain", "did:a:stranger", ["python"]),
    ("gwo_bf_fixture", "did:a:mine", ["python", "fixture:console-suite"]),     # a suite's test order (V0681 80-F2's marker)
    ("gwo_bf_scalar", "did:a:stranger", "fixture:not-a-list"),                  # not an array: it carries no tags, whatever its text
)


async def _bf_seed(w):
    async with w.mk() as s:
        for oid, poster, skills in BF_ORDERS:
            await s.execute(text("INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, created_at, "
                                 "required_skills) VALUES (:id, :p, :t, 5, 'ECU', 0, 'open', :at, CAST(:rs AS JSONB))"),
                            {"id": oid, "p": poster, "t": f"order {oid}", "at": T, "rs": json.dumps(skills)})
        await s.commit()


async def test_the_desk_board_leaves_out_a_suites_test_order_as_the_guild_board_does(w):
    """An order a test suite tagged in its required_skills stays off the desk's board (GET /work-items?scope=board), as it stays off the
    Guild board (routers/guild.py _board_rows); a plain order and one whose required_skills is not an array stay on both. RED before: the
    desk's board listed the tagged order."""
    await _bf_seed(w)
    keys = {i["key"] for i in (await _get(w, "/api/v1/work-items?scope=board&limit=100")).json()["items"]}
    assert "order:gwo_bf_fixture" not in keys
    assert keys == {"order:gwo_w01", "order:gwo_w04", "order:gwo_w05", "order:gwo_bf_plain", "order:gwo_bf_scalar"}
    async with w.mk() as s:
        guild_board = {r["id"] for r in await guild._board_rows("open", 200, s)}
    assert {k.split(":", 1)[1] for k in keys} == guild_board       # one rule: both boards list the same open orders


async def test_a_poster_still_reads_its_own_test_order_and_an_administrator_every_one(w):
    """scope=mine and scope=all stay as they were: the owner of the posting agent still reads its suite's test order, and so does an
    administrator."""
    await _bf_seed(w)
    mine = {i["key"] for i in (await _get(w, "/api/v1/work-items?scope=mine&limit=100", f"{ME}")).json()["items"]}
    every = {i["key"] for i in (await _get(w, "/api/v1/work-items?scope=all&limit=100", "1:admin")).json()["items"]}
    assert "order:gwo_bf_fixture" in mine and "order:gwo_bf_fixture" in every
    assert "order:gwo_bf_fixture" not in {i["key"] for i in (await _get(w, "/api/v1/work-items?scope=mine&limit=100",
                                                                          f"{STRANGER}")).json()["items"]}


async def test_a_suites_test_order_still_opens_by_its_reference(w):
    """As on the Guild, where such an order still opens by its id: the desk's one-item read finds it, read as the board's."""
    await _bf_seed(w)
    r = await _get(w, "/api/v1/work-items/gwo_bf_fixture")
    assert r.status_code == 200, r.text
    assert r.json()["scope"] == "board" and r.json()["item"]["key"] == "order:gwo_bf_fixture"
