"""An organization's owner or admin cancels its open work order (POST /organizations/{org_id}/work-orders/{oid}/cancel).

V0651 gave the Guild's cancel route a `body = Body(None)`, and this route kept calling the route function without one: the
function received the Body marker itself, read `.reason` on it, and the organization's cancel answered 500. It now calls
the Guild's `_cancel`, whose body default is None.

1. Through the real routes on a REAL Postgres, the escrow's two money legs kept in a small ledger: the owner posts an
   order; a plain member's cancel is refused; the owner's cancel answers cancelled, the bounty is back in the
   organization's treasury exactly once, the order's escrow is empty, the order reads cancelled; a second cancel answers 409
   and moves nothing.
2. The class: no code calls a route function directly while leaving out a parameter whose default is a FastAPI marker.

Part 1 is skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never
silently passed. Part 2 needs no database and always runs.
"""
from __future__ import annotations

import ast
import datetime as dt
import os
import pathlib
import types
import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import agentvault_registry

URL = os.environ.get("ORGS_TEST_DB")
START = Decimal(100)


@pytest.fixture
async def maker(monkeypatch):
    if not URL:
        pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.")
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


async def _seed(maker):
    """An organization with its own treasury, its owner and one plain member."""
    from agentvault_registry.models import Agent, Developer, Organization, OrganizationMember
    async with maker() as s:
        devs = []
        for name in ("owner", "member"):
            d = Developer(name=f"{name}-{uuid.uuid4().hex[:6]}", email=f"{name}{uuid.uuid4().hex[:6]}@test.local",
                          hashed_password="x", is_verified=True)
            s.add(d)
            devs.append(d)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=devs[0].id, status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{uuid.uuid4().hex[:6]}",
                           owner_id=devs[0].id, is_active=True, settings={}, treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        for dev, role in ((devs[0], "owner"), (devs[1], "member")):
            s.add(OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=dev.id, role=role,
                                     is_active=True))
        await s.commit()
        return types.SimpleNamespace(owner=devs[0].id, member=devs[1].id, org=org.id, treasury=treasury)


@pytest.fixture
def rail(monkeypatch):
    """The organization's routes and the Guild as written; the money is a small ledger (the treasury and each order's
    escrow), and the doors to other services are left out."""
    from agentvault_registry.routers import guild
    from agentvault_registry.routers import organizations as orgs
    from agentvault_registry.services import admin_audit, guild_live_card, jurisdiction, organization_service
    from agentvault_registry.services.exchange_service import mover
    from agentvault_registry.services.idempotency import cache
    ledger = types.SimpleNamespace(treasury=START, escrow={}, legs=[], orgs=orgs)

    async def nothing(*a, **k):
        return None

    async def lookup(scope, key, body, principal=None):
        return None, None

    async def balance(did):
        return ledger.treasury

    async def deposit(did, amount, oid, *a, **k):
        amount = Decimal(str(amount))
        ledger.treasury -= amount
        ledger.escrow[oid] = ledger.escrow.get(oid, Decimal(0)) + amount
        ledger.legs.append(("hold", oid, amount))

    async def payout(db, did, amount, oid, leg, *a, **k):
        amount = Decimal(str(amount))
        ledger.treasury += amount
        ledger.escrow[oid] -= amount
        ledger.legs.append((leg, oid, amount))

    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(cache, "idempotency_lookup", lookup)
    monkeypatch.setattr(cache, "idempotency_store", nothing)
    monkeypatch.setattr(mover, "agent_balance", balance)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", nothing)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", deposit)
    from agentvault_registry.services import escrow as escrow_rail
    real_moved = escrow_rail.moved_under

    async def _moved(db, refs):                  # the ledger's rows: a post with an order id asks before it sends its bounty (90-GW)
        refs = list(refs)
        if not all(r.endswith((":hold", ":hold_back")) for r in refs):      # 91-SI: a post also asks for its give-back's name
            return await real_moved(db, refs)
        return {f"guildref:{o}:hold": a for leg, o, a in ledger.legs if leg == "hold" and f"guildref:{o}:hold" in refs}
    monkeypatch.setattr(escrow_rail, "moved_under", _moved)
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", payout)
    monkeypatch.setattr(guild, "_refund_all_stakes", nothing)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", nothing)
    monkeypatch.setattr(organization_service, "_emit_org_event", nothing)
    return ledger


async def _as(maker, dev_id):
    from agentvault_registry.models import Developer
    async with maker() as s:
        return await s.get(Developer, dev_id)


async def _cancel(rail, maker, seed, who, oid):
    dev = await _as(maker, who)
    async with maker() as db:
        return await rail.orgs.cancel_org_work_order(org_id=seed.org, oid=oid, current_developer=dev, db=db)


async def _status(maker, oid):
    async with maker() as s:
        return (await s.execute(text("SELECT status FROM guild_work_orders WHERE id = :o"), {"o": oid})).scalar()


async def test_the_owners_cancel_gives_the_bounty_back_once_and_a_member_or_a_second_cancel_moves_nothing(maker, rail):
    seed = await _seed(maker)
    dev = await _as(maker, seed.owner)
    async with maker() as db:
        posted = await rail.orgs.post_org_work_order(rail.orgs.OrgWorkOrderCreate(title="t", bounty="6"), org_id=seed.org,
                                                     idempotency_key="k-cancel", current_developer=dev, db=db)
    oid = posted["order_id"]
    assert rail.treasury == START - 6 and rail.escrow[oid] == 6 and await _status(maker, oid) == "open"

    with pytest.raises(HTTPException) as e:
        await _cancel(rail, maker, seed, seed.member, oid)
    assert e.value.status_code == 403, e.value.detail
    assert rail.treasury == START - 6 and await _status(maker, oid) == "open" and len(rail.legs) == 1

    answer = await _cancel(rail, maker, seed, seed.owner, oid)
    assert answer["status"] == "cancelled" and answer["order_id"] == oid and answer["refund"] == 6.0, answer
    assert rail.treasury == START and rail.escrow[oid] == 0
    assert [leg for leg in rail.legs if leg[0] == "refund"] == [("refund", oid, Decimal("6.0000000000"))]
    assert await _status(maker, oid) == "cancelled"
    async with maker() as s:
        events = (await s.execute(text("SELECT event_type FROM guild_order_events WHERE order_id = :o ORDER BY seq"),
                                  {"o": oid})).scalars().all()
    assert "cancelled" in events and "refunded" in events, events

    with pytest.raises(HTTPException) as e:
        await _cancel(rail, maker, seed, seed.owner, oid)
    assert e.value.status_code == 409, e.value.detail
    assert rail.treasury == START and rail.escrow[oid] == 0 and len(rail.legs) == 2


# ── the class: a route function called directly while a marker default is left out ─────────────────────────────────

_MARKERS = {"Body", "Query", "Header", "Form", "File", "Cookie", "Path"}


def _marker(node) -> str:
    if not isinstance(node, ast.Call):
        return ""
    name = getattr(node.func, "id", getattr(node.func, "attr", ""))
    return name if name in _MARKERS else ""


def _trees(root: pathlib.Path):
    return {p: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(root.rglob("*.py"))}


def _routes(trees):
    """{(router module, function): (its positional parameters, {parameter: marker})} for every decorated route."""
    out = {}
    for path, tree in trees.items():
        if "routers" not in path.parts:
            continue
        for fn in tree.body:
            if not isinstance(fn, ast.AsyncFunctionDef) or not any(
                    isinstance(d, ast.Call) and getattr(d.func, "attr", "") in ("get", "post", "put", "delete", "patch")
                    for d in fn.decorator_list):
                continue
            args = fn.args.posonlyargs + fn.args.args
            defaults = [None] * (len(args) - len(fn.args.defaults)) + list(fn.args.defaults)
            pairs = list(zip(args, defaults)) + list(zip(fn.args.kwonlyargs, fn.args.kw_defaults))
            marked = {a.arg: _marker(d) for a, d in pairs if _marker(d)}
            if marked:
                out[(path.stem, fn.name)] = ([a.arg for a in args], marked)
    return out


def direct_calls_leaving_a_marker(root: pathlib.Path):
    """["file:line calls module.function without {parameter: marker}"]: imports are read in the scope that makes them, so
    two functions of one file may import different modules' functions of one name."""
    trees = _trees(root)
    routes = _routes(trees)
    modules = {m for m, _f in routes}
    found = []

    class Calls(ast.NodeVisitor):
        def __init__(self, path):
            self.path = path
            own = {f: (path.stem, f) for m, f in routes if m == path.stem} if "routers" in path.parts else {}
            self.scopes = [own]

        def _lookup(self, name):
            for scope in reversed(self.scopes):
                if name in scope:
                    return scope[name]
            return None

        def visit_ImportFrom(self, node):
            stem = (node.module or "").split(".")[-1]
            for a in node.names:
                local = a.asname or a.name
                if (stem, a.name) in routes:
                    self.scopes[-1][local] = (stem, a.name)
                elif a.name in modules:
                    self.scopes[-1][local] = a.name
                else:
                    self.scopes[-1][local] = None

        def _scoped(self, node):
            self.scopes.append({})
            self.generic_visit(node)
            self.scopes.pop()

        visit_FunctionDef = _scoped
        visit_AsyncFunctionDef = _scoped

        def visit_Call(self, node):
            self.generic_visit(node)
            f, key = node.func, None
            if isinstance(f, ast.Name):
                got = self._lookup(f.id)
                key = got if isinstance(got, tuple) else None
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                got = self._lookup(f.value.id)
                key = (got, f.attr) if isinstance(got, str) else None
            if key not in routes or any(isinstance(a, ast.Starred) for a in node.args) \
                    or any(k.arg is None for k in node.keywords):
                return
            params, marked = routes[key]
            given = set(params[: len(node.args)]) | {k.arg for k in node.keywords}
            left = {p: m for p, m in marked.items() if p not in given}
            if left:
                found.append(f"{self.path.relative_to(root).as_posix()}:{node.lineno} calls {key[0]}.{key[1]} "
                             f"without {left}")

    for path, tree in trees.items():
        Calls(path).visit(tree)
    return found


def test_no_code_calls_a_route_function_leaving_out_a_marker_default():
    assert direct_calls_leaving_a_marker(pathlib.Path(agentvault_registry.__file__).parent) == []


def test_CONTROL_the_scan_names_a_direct_call_that_leaves_the_marker_out(tmp_path):
    routers = tmp_path / "routers"
    routers.mkdir()
    (routers / "guild.py").write_text(
        "@router.post('/x')\nasync def cancel(oid, db, body=Body(None)):\n    return body\n\n\n"
        "async def inside(oid, db):\n    return await cancel(oid, db)\n")
    (routers / "orgs.py").write_text(
        "async def route(oid, db):\n    from ..routers import guild as _g\n    return await _g.cancel(oid, db)\n\n\n"
        "async def passes_it(oid, db):\n    from ..routers import guild as _g\n    return await _g.cancel(oid, db, None)\n\n\n"
        "async def other_name(x):\n    from ..routers.other import cancel\n    return await cancel(x)\n")
    found = direct_calls_leaving_a_marker(tmp_path)
    assert found == ["routers/guild.py:7 calls guild.cancel without {'body': 'Body'}",
                     "routers/orgs.py:3 calls guild.cancel without {'body': 'Body'}"], found
