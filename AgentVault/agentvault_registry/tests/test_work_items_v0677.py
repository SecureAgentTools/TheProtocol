"""V0677 77-W1 (order gwo_a9f66c693be265511ac95a13; DESIGN_2026-11-25_WORK_DESK.md, part W1): the work-items read, without a database.

The design's proof for W1 is "two pages of a walk return every item once (a test on the compiled statement, with rows sharing one instant);
an unknown filter is echoed as not applied". This file holds the statement's half and the echo's rule; the walk itself, with rows sharing one
instant, runs on a real Postgres in tests/test_work_items_v0677_db.py. Beside them: the switch (off unless set, 403 before anything is read,
out of the schema), the public configuration naming it, the phase of every status word the rails write, a name that is an address is no
name, and nothing here writes or moves a unit.
RED before: no module work_items.
"""
from __future__ import annotations

import ast
import datetime as dt
import inspect
import json
import os
import re
import subprocess
import sys
import textwrap

import pytest

from agentvault_registry.services import work_items as wi

T0 = dt.datetime(2026, 11, 25, 12, 0, 0, 123456, tzinfo=dt.timezone.utc)


# ── the switch ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_switch_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("WORK_ITEMS_ENABLED", raising=False)
    assert wi.enabled() is False
    for word, want in (("true", True), ("ON", True), ("1", True), ("yes", True), ("", False), ("off", False), ("shadow", False),
                       ("enforce", False)):
        monkeypatch.setenv("WORK_ITEMS_ENABLED", word)
        assert wi.enabled() is want, word


class _NoReads:
    async def execute(self, *a, **k):
        raise AssertionError("the work-items read touched the database")


def _client(monkeypatch, *, developer=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import work_items as routes
    from agentvault_registry.security import get_current_developer_optional

    async def no_db():
        yield _NoReads()

    async def dev():
        return developer
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db] = no_db
    app.dependency_overrides[get_current_developer_optional] = dev
    return TestClient(app)


def test_off_both_routes_answer_403_before_anything_is_read(monkeypatch):
    monkeypatch.setenv("WORK_ITEMS_ENABLED", "off")
    c = _client(monkeypatch)
    for path in ("/api/v1/work-items", "/api/v1/work-items?scope=board&colour=red", "/api/v1/work-items/gwo_x",
                 "/api/v1/work-items/ctr_x?cursor=%%%"):
        r = c.get(path)
        assert r.status_code == 403 and "WORK_ITEMS_ENABLED" in r.text, (path, r.status_code, r.text)


def test_the_scope_rules_refuse_before_anything_is_read(monkeypatch):
    """mine needs a developer token; all is the administrators'; role names your own side; a bad word is refused in the read's own
    sentence; a cursor this read did not give is refused, never read as the first page."""
    monkeypatch.setenv("WORK_ITEMS_ENABLED", "on")
    anon = _client(monkeypatch)
    r = anon.get("/api/v1/work-items")
    assert r.status_code == 401 and "scope=board" in r.text, r.text
    from types import SimpleNamespace
    member = _client(monkeypatch, developer=SimpleNamespace(id=7, is_admin=False))
    r = member.get("/api/v1/work-items?scope=all")
    assert r.status_code == 403 and "administrators" in r.text, r.text
    for q, word in (("scope=board&role=payer", "scope=mine"), ("scope=everything", "scope"), ("state=finished", "state"),
                    ("kind=bid", "kind"), ("registry=mars", "registry"), ("role=judge", "role"), ("cursor=not-a-cursor", "cursor")):
        r = member.get("/api/v1/work-items?" + q)
        assert r.status_code == 422 and word in r.text, (q, r.status_code, r.text)
    r = member.get("/api/v1/work-items/../../etc")
    assert r.status_code in (404, 422), r.text


def test_off_leaves_the_routes_out_of_the_schema(monkeypatch):
    from agentvault_registry.main import app
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None
    assert not [p for p in spec["paths"] if p.startswith("/api/v1/work-items")]


def _served_schema() -> dict:
    """A fresh process under WORK_ITEMS_ENABLED=on (the schema follows the switch the process was started with)."""
    code = textwrap.dedent("""
        import json, os
        os.makedirs("/tmp/prom_multiproc_reg", exist_ok=True)
        from agentvault_registry.main import app
        spec = app.openapi()
        print("RESULT " + json.dumps({p: ops for p, ops in spec["paths"].items() if p.startswith("/api/v1/work-items")}))
    """)
    run = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, WORK_ITEMS_ENABLED="true"), capture_output=True, text=True,
                         timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stderr[-2000:]
    return json.loads(line[len("RESULT "):])


def test_served_documents_the_two_routes_in_the_public_wording():
    from tests.test_route_texts_public_wording import hits
    paths = _served_schema()
    assert sorted(paths) == ["/api/v1/work-items", "/api/v1/work-items/{ref}"]
    found = []
    for path, ops in paths.items():
        for method, op in ops.items():
            for field in ("summary", "description"):
                found += [f"{method} {path} {field}: {h}" for h in hits(op.get(field) or "")]
            for prm in op.get("parameters") or []:
                found += [f"{method} {path} {prm.get('name')}: {h}" for h in hits(prm.get("description") or "")]
    assert not found, found


def test_the_public_configuration_names_the_switch_from_the_function_the_routes_refuse_on(monkeypatch):
    import asyncio
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv
    from agentvault_registry.routers import work_items as routes

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    for word, want in (("", False), ("off", False), ("true", True)):
        monkeypatch.setenv("WORK_ITEMS_ENABLED", word)
        assert asyncio.run(route.endpoint())["work_items_enabled"] is want, word
        assert routes.work_items_served() is want and wi.enabled() is want
    src = inspect.getsource(M)
    assert '"work_items_enabled": _work_items_enabled()' in src and "from agentvault_registry.services.work_items import enabled as _work_items_enabled" in src


# ── pages: the statement as Postgres receives it (§DIRFEED-2: pinned compiled, never by paging a fixture) ──────────────────

ORDER_BY = "ORDER BY w.created_at DESC, w.item_key DESC"
CURSOR = "(w.created_at, w.item_key) < (CAST(:cursor_at AS TIMESTAMPTZ), CAST(:cursor_key AS VARCHAR))"


def _breaks_ties(sql: str) -> bool:
    """A page boundary inside one instant loses nothing and repeats nothing: the order ends on a key unique across the whole read, and
    the cursor is the same pair compared as one row."""
    return sql.rstrip().endswith(ORDER_BY + " LIMIT :lim") and (":cursor_at" not in sql or CURSOR in sql)


SERVED = {"orders": True, "contracts": True, "tests": True}


@pytest.mark.parametrize("scope", ["mine", "board", "all"])
def test_every_page_orders_on_a_key_unique_across_the_read(scope):
    sql, params = wi.statement(scope=scope, applied={"scope": scope}, served=SERVED, cursor=(T0, "order:gwo_b"), limit=2,
                               developer_id=7)
    assert _breaks_ties(sql), sql[-400:]
    assert params["cursor_at"] == T0 and params["cursor_key"] == "order:gwo_b" and params["lim"] == 3     # one more: is there a next page
    for prefix in ("'order:' || o.id", "'contract:' || c.id", "'replica:' || r.cid"):
        assert sql.count(prefix) == 1, prefix                                                                # three sources, one key each
    first, _ = wi.statement(scope=scope, applied={"scope": scope}, served=SERVED, cursor=None, limit=50, developer_id=7)
    assert _breaks_ties(first) and ":cursor_at" not in first


def test_the_check_can_fail():
    # a page ordered on the instant alone, and a cursor on the instant alone (the shape §DIRFEED-2 found twice)
    assert not _breaks_ties("SELECT * FROM w ORDER BY w.created_at DESC LIMIT :lim")
    assert not _breaks_ties("SELECT * FROM w WHERE w.created_at < :cursor_at ORDER BY w.created_at DESC, w.item_key DESC LIMIT :lim")


def test_an_order_and_the_contract_it_opened_are_one_row():
    """A contract any order names (its contract_id, the mirror's link) or that names an order (origin guild, origin_ref) is never a row of
    its own: it rides on its order's row."""
    sql, _ = wi.statement(scope="all", applied={"scope": "all"}, served=SERVED, cursor=None, limit=10, developer_id=None)
    assert "NOT EXISTS (SELECT 1 FROM guild_work_orders x WHERE x.contract_id = c.id)" in sql
    assert "NOT (c.origin_surface = 'guild' AND EXISTS (SELECT 1 FROM guild_work_orders x2 WHERE x2.id = c.origin_ref))" in sql
    assert "o.contract_id AS contract_id" in sql


def test_a_rail_this_registry_does_not_serve_is_not_read():
    only_orders, _ = wi.statement(scope="all", applied={"scope": "all"}, served={"orders": True, "contracts": False, "tests": True},
                                  cursor=None, limit=10, developer_id=None)
    assert "FROM guild_work_orders o" in only_orders and "FROM contracts c" not in only_orders and "contract_replicas" not in only_orders
    only_contracts, _ = wi.statement(scope="all", applied={"scope": "all"}, served={"orders": False, "contracts": True, "tests": True},
                                     cursor=None, limit=10, developer_id=None)
    assert "FROM guild_work_orders o" not in only_contracts and "FROM contracts c" in only_contracts
    assert wi.statement(scope="all", applied={"scope": "all"}, served={"orders": False, "contracts": False, "tests": True}, cursor=None,
                        limit=10, developer_id=None) == (None, {})


def test_every_filter_is_a_bound_value_never_text_in_the_statement():
    applied = {"scope": "mine", "role": "payer", "kind": "order", "state": ["open", "agreed"], "agent": "did:x:'; DROP TABLE agents; --",
               "org": "org-'x", "registry": "elsewhere", "has_test": True, "in_dispute": False}
    sql, params = wi.statement(scope="mine", applied=applied, served=SERVED, cursor=None, limit=10, developer_id=7)
    assert "DROP TABLE" not in sql and "org-'x" not in sql
    assert params["agent"] == applied["agent"] and params["org"] == "org-'x" and params["phases"] == ["open", "agreed"]
    assert params["dev"] == 7


# ── the cursor ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_cursor_round_trips_at_full_precision_and_a_foreign_one_is_refused():
    raw = wi.encode_cursor(T0, "contract:ctr_ab")
    assert re.fullmatch(r"[A-Za-z0-9_-]+", raw)
    assert wi.decode_cursor(raw) == (T0, "contract:ctr_ab")
    for bad in ("x", "%%%", wi.encode_cursor(T0, "contract:ctr_ab")[:-3], "eyJ2IjogOX0", "eyJ2IjoxLCJ0IjoibGF0ZXIiLCJrIjoib3JkZXI6eCJ9"):
        with pytest.raises(wi.WorkItemsRefusal) as e:
            wi.decode_cursor(bad)
        assert e.value.status_code == 422 and "cursor" in e.value.sentence, bad


# ── the filters it applied, echoed back ───────────────────────────────────────────────────────────────────────────────────

def test_an_unknown_filter_is_echoed_as_not_applied_and_a_known_one_that_cannot_run_says_why():
    applied, not_applied = wi.parse_filters({"scope": "mine", "state": ["open,agreed"], "has_test": True},
                                            query_keys=["scope", "state", "colour", "has_test", "limit", "shape"],
                                            developer=True, admin=False, tests_served=False)
    assert applied == {"scope": "mine", "state": ["open", "agreed"]}
    names = {n["name"]: n["why"] for n in not_applied}
    assert set(names) == {"colour", "shape", "has_test"}
    assert "not a filter of this read" in names["colour"] and "GUILD_ACCEPTANCE_MODE" in names["has_test"]
    applied, not_applied = wi.parse_filters({"scope": "board"}, query_keys=["scope"], developer=False, admin=False, tests_served=True)
    assert applied == {"scope": "board"} and not_applied == []


# ── the state: a phase for every status word the rails write, never a guess ───────────────────────────────────────────────

ORDER_WORDS = ("open", "awarded", "submitted", "settling", "verified", "settled", "disputed", "resolving", "resolved", "cancelled",
               "refunded", "expired")
CONTRACT_WORDS = ("draft", "offered", "agreed", "in_progress", "completed", "disputed", "cancelled", "expired")


def test_every_status_word_has_its_phase_and_an_unknown_word_is_unknown():
    for w in ORDER_WORDS:
        assert wi.phase_of("order", w) in wi.PHASES and wi.phase_of("order", w) != "unknown", w
    for w in CONTRACT_WORDS:
        assert wi.phase_of("contract", w) in wi.PHASES and wi.phase_of("contract", w) != "unknown", w
    assert wi.phase_of("order", "awarded") == "agreed" and wi.phase_of("contract", "in_progress") == "delivered"
    assert wi.phase_of("order", "resolving") == "disputed" and wi.phase_of("contract", "completed") == "settled"
    assert wi.phase_of("order", "teleported") == "unknown" and wi.phase_of("contract", None) == "unknown"
    # the phase the statement filters on is the one the rows say: the SQL is made from the same two tables
    case = wi.phase_sql()
    for w in ORDER_WORDS:
        assert f"WHEN '{w}' THEN '{wi.phase_of('order', w)}'" in case, w
    for w in CONTRACT_WORDS:
        assert f"WHEN '{w}' THEN '{wi.phase_of('contract', w)}'" in case, w


def test_the_status_words_pinned_here_are_the_ones_the_rails_write():
    """Read from the code: every status the Guild's and the contracts' rails and reapers write on an order or a contract is in the tables
    above (a new word makes this fail, and its phase is then decided, never guessed). The mirror writes the contract words of its own map."""
    from agentvault_registry.background_tasks import contract_reaper, guild_order_reaper
    from agentvault_registry.routers import contracts, contracts_v2, guild, org_commission
    from agentvault_registry.services import contract_settlement, guild_contract_mirror
    pat = re.compile(r"UPDATE\s+(guild_work_orders|contracts)\s+SET\s+status\s*=\s*'([a-z_]+)'")
    written = {"guild_work_orders": set(), "contracts": set()}
    for mod in (guild, contracts, contracts_v2, contract_settlement, org_commission, guild_order_reaper, contract_reaper):
        for table, word in pat.findall(inspect.getsource(mod)):
            written[table].add(word)
    assert written["guild_work_orders"] and written["contracts"], written      # the census reads something
    assert written["guild_work_orders"] <= set(ORDER_WORDS), written["guild_work_orders"] - set(ORDER_WORDS)
    assert written["contracts"] <= set(CONTRACT_WORDS), written["contracts"] - set(CONTRACT_WORDS)
    assert {c for c, _m in guild_contract_mirror._MAP.values()} <= set(CONTRACT_WORDS)
    assert set(guild_contract_mirror._MAP) <= set(ORDER_WORDS)


# ── a name is never an address ────────────────────────────────────────────────────────────────────────────────────────────

def test_a_registry_is_named_by_its_card_or_its_row_and_an_address_is_no_name():
    o = "https://asia.example.org"
    card = {"identity": {"registry_name": "ASIA", "display_name": "Asia frame"}}
    assert wi.registry_name("asia", card, True, o) == "ASIA"                          # the signed card's own name
    assert wi.registry_name("asia", card, False, o) == "asia"                         # an unverified card says nothing: the row's name
    assert wi.registry_name("asia.example.org", None, False, o) is None               # a row named by its host is no name
    assert wi.registry_name("https://asia.example.org", None, False, o) is None
    assert wi.registry_name(None, {"identity": {"registry_name": "https://x.example"}}, True, o) is None
    assert wi.registry_name("", None, False, o) is None


def test_this_registry_names_itself_as_its_card_does(monkeypatch):
    from agentvault_registry.services import registry_card_builder as rcb
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "EU")
    assert wi.self_name() == rcb.federation_name() == "EU"
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "https://eu.example.org")
    assert wi.self_name() is None


# ── what it must never do: write, or move a unit ──────────────────────────────────────────────────────────────────────────

def test_nothing_here_writes_or_moves_a_unit():
    from agentvault_registry.routers import work_items as routes
    for mod in (wi, routes):
        tree = ast.parse(inspect.getsource(mod))
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert not [s for s in strings if re.search(r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|TRUNCATE)\b", s, re.I)], mod
        imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
                   {a.name for n in ast.walk(tree) if isinstance(n, (ast.ImportFrom, ast.Import)) for a in n.names}
        assert not [m for m in imported if any(w in m.lower() for w in ("teg", "escrow", "transfer", "settle", "treasury"))], imported
        assert "commit(" not in inspect.getsource(mod), mod


# ── V0682 82-BF: the desk's board asks the Guild board's own test-fixture rule ────────────────────────────────────────────────────────────

def test_the_board_list_asks_the_guild_boards_fixture_rule():
    """scope=board's list carries the Guild board's predicate (routers/guild.py no_fixture_tag_sql) with its prefix bound as a value; the
    one-item read by reference does not (an order still opens by its id, as on the Guild); scope=mine and scope=all never carry it."""
    from agentvault_registry.routers import guild
    rule = guild.no_fixture_tag_sql("f")
    sql, params = wi.statement(scope="board", applied={"scope": "board"}, served=SERVED, cursor=None, limit=10, developer_id=None)
    assert rule in sql and params["fx"] == guild.FIXTURE_TAG_PREFIX
    one, one_params = wi.statement(scope="board", applied={"scope": "board", "_ref": "gwo_x"}, served=SERVED, cursor=None, limit=1,
                                   developer_id=None)
    assert rule not in one and "fx" not in one_params
    for scope in ("mine", "all"):
        other, other_params = wi.statement(scope=scope, applied={"scope": scope}, served=SERVED, cursor=None, limit=10, developer_id=7)
        assert rule not in other and "fx" not in other_params, scope


def test_the_desk_holds_no_second_copy_of_the_marker():
    """One rule: the prefix is written once, in routers/guild.py; services/work_items.py reads it from there."""
    src = inspect.getsource(wi)
    assert '"fixture:' not in src and "'fixture:" not in src
    assert "FIXTURE_TAG_PREFIX" in src and "no_fixture_tag_sql" in src
