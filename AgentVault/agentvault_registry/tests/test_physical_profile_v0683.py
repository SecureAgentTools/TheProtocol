"""V0683 83-PB: the physical profile extension and the witnessed agreed test, without a database.

- the physical profile extension (services/physical_agent_card, its closed schema pinned by its bytes): every object in
  it is closed; numbers are decimal strings; a card is checked placement first, then the schema, then the rules it
  cannot state (a declaration from the future, how a machine parks); PHYSICAL_PROFILES_MODE off reads nothing, shadow
  writes and says what on would refuse, on refuses (at create, at update, at the pull, and the validate route says so),
  an unknown value reads as off;
- a reader shows every value as declared, never as checked; a machine is available only while its agent is active and
  its proxy read it idle or working recently;
- discovery carries one filter group per extension where its switch serves it (physical, compute, beside quantum), and
  under off a page with their parameters is the page it was;
- the read routes answer 403 under off;
- the agreed tests take the kind witnessed (k of n named witnesses) only where the registry serves physical profiles.

RED on v0683/83-ph's tip (3da0ed96a): the modules and the kind do not exist.
"""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
import hashlib
import json
import os
import uuid
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import pytest  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agentvault_registry import schemas  # noqa: E402

PURI = "https://theprotocol.cloud/extensions/v1/physical/profile"
CURI = "https://theprotocol.cloud/extensions/v1/compute/workload"
PSCHEMA_SHA256 = "9f908e8e35fbba6c1ff9aed003e813b9142393d280917b86c525ec731d833922"
NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)


def _pext(**over):
    from agentvault_registry.services import physical_agent_card as P
    ext = copy.deepcopy(P.schema()["examples"][0])
    ext["params"].update(over)
    return ext


def _pcard(ext=None):
    return {"protocolVersion": "1.0", "humanReadableId": "plant/fx6", "agentVersion": "1.0.0", "name": "Forklift FX-6",
            "description": "A forklift in hall 3.", "url": "https://plant.example.org/a2a", "provider": {"name": "Example Plant"},
            "capabilities": {"streaming": False}, "authSchemes": [{"scheme": "bearer"}],
            "extensions": [ext if ext is not None else _pext()]}


def _bad_pcard():
    return _pcard(_pext(payload_max_kg=600))


@pytest.fixture
def pmode(monkeypatch):
    def set_(m):
        if m is None:
            monkeypatch.delenv("PHYSICAL_PROFILES_MODE", raising=False)
        else:
            monkeypatch.setenv("PHYSICAL_PROFILES_MODE", m)
    set_(None)
    monkeypatch.delenv("COMPUTE_WORKLOADS_MODE", raising=False)
    monkeypatch.delenv("QUANTUM_WORKLOADS_MODE", raising=False)
    return set_


# ── the extension ────────────────────────────────────────────────────────────

def test_the_physical_schema_carries_its_pinned_bytes_and_every_object_in_it_is_closed():
    from agentvault_registry.services import physical_agent_card as P
    raw = P.schema_path().read_bytes()
    assert hashlib.sha256(raw).hexdigest() == PSCHEMA_SHA256 == P.SCHEMA_SHA256
    schema = json.loads(raw)
    open_objects = []

    def walk(node, where):
        if isinstance(node, dict):
            if node.get("type") == "object" and node.get("additionalProperties") is not False:
                open_objects.append(where)
            for k, v in node.items():
                walk(v, f"{where}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{where}[{i}]")
    walk({k: v for k, v in schema.items() if k != "examples"}, "$")
    assert open_objects == []
    assert P.check(_pcard()) == [], "the schema's own example is a valid card"


def test_a_physical_card_is_checked_member_by_member_and_a_number_is_never_a_float():
    from agentvault_registry.services import physical_agent_card as P
    assert P.check({"name": "plain"}) == []
    cases = [
        (_pext(payload_max_kg=600), "params.payload_max_kg"),
        (_pext(max_speed_mps="1,5"), "params.max_speed_mps"),
        (_pext(max_force_n="-3"), "params.max_force_n"),
        (_pext(kinematic_class="spaceship"), "params.kinematic_class"),
        (_pext(site_id="hall 3"), "params.site_id"),
        (_pext(zone_ids=["a", "a"]), "params.zone_ids"),
        (_pext(jurisdiction="Germany"), "params.jurisdiction"),
        (_pext(evidence_key_id="XYZ"), "params.evidence_key_id"),
        (_pext(controller={"vendor": "v", "model": "m"}), "params.controller"),
        (_pext(control_protocol={"name": "telepathy", "version": "1"}), "params.control_protocol.name"),
        (_pext(compute_card_ref="not-a-did"), "params.compute_card_ref"),
        (_pext(operator_badge="1234"), "params"),
        (_pext(as_of="yesterday"), "params.as_of"),
    ]
    for ext, where in cases:
        problems = P.check(_pcard(ext))
        assert problems and all(x.startswith(where) for x in problems), (where, problems)
    no_site = _pext()
    del no_site["params"]["site_id"]
    assert P.check(_pcard(no_site))[0].startswith("params")
    later = (NOW + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sem = [
        (_pcard(_pext(as_of=later)), "later than this registry's clock"),
        (_pcard(_pext(safe_park={"supported": True})), "names how"),
        (_pcard(_pext(safe_park={"supported": False, "protocol": "x"})), "names no protocol"),
        (_pcard(_pext(safe_park={"supported": False})), None),
    ]
    for card, said in sem:
        problems = P.check(card, now=NOW)
        assert (problems == []) if said is None else (len(problems) == 1 and said in problems[0]), (said, problems)
    misplaced = _pcard()
    misplaced["capabilities"]["extensions"] = [_pext()]
    assert "belongs in the card's top-level extensions[]" in P.check(misplaced)[0]
    doubled = _pcard()
    doubled["extensions"].append(_pext())
    assert "carries 2" in P.check(doubled)[-1]


def test_the_physical_switch_is_off_by_default_and_an_unknown_value_reads_as_off(pmode, monkeypatch):
    from agentvault_registry.core.physical_mode import physical_profiles_mode
    from agentvault_registry.services import physical_agent_card as P
    assert physical_profiles_mode() == "off" and not P.served()
    for raw, want in (("shadow", "shadow"), (" ON ", "on"), ("off", "off"), ("enforce", "off"), ("true", "off")):
        pmode(raw)
        assert physical_profiles_mode() == want, raw
    pmode("off")
    monkeypatch.setattr(P, "check", lambda *a, **k: (_ for _ in ()).throw(AssertionError("off must not run the check")))
    assert P.gate(_bad_pcard(), where="create") is None


class _Db:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        return None

    async def refresh(self, obj, *a, **k):
        return None

    async def rollback(self):
        return None

    async def get(self, *a, **k):
        return None

    async def execute(self, *a, **k):
        raise RuntimeError("no database here")


def test_shadow_writes_and_says_what_on_refuses_at_create_update_and_the_validate_route(pmode, caplog):
    from agentvault_registry.crud import agent_card as crud
    from agentvault_registry.routers import utils as U
    from agentvault_registry.services import physical_agent_card as P

    def create(card):
        db = _Db()
        return db, asyncio.run(crud.create_agent_card(db=db, developer_id=7, card_create=schemas.AgentCardCreate(card_data=card)))

    def validate(card):
        return asyncio.run(U.validate_agent_card(schemas.AgentCardValidationRequest(card_data=card)))

    db, out = create(_bad_pcard())                                            # off: stored as given, not read
    assert db.added == [out] and validate(_bad_pcard()).detail is None
    pmode("shadow")
    with caplog.at_level("WARNING"):
        db, out = create(_bad_pcard())
    assert db.added == [out] and "[PHYSICAL-SHADOW] create" in caplog.text
    sh = validate(_bad_pcard())
    assert sh.is_valid is True and "payload_max_kg" in (sh.detail or "") and "PHYSICAL_PROFILES_MODE=shadow" in sh.detail
    assert P.gate(_pcard(), where="create") is None
    pmode("on")
    with pytest.raises(ValueError, match="Invalid physical profile extension"):
        create(_bad_pcard())
    on = validate(_bad_pcard())
    assert on.is_valid is False and "Invalid physical profile extension" in (on.detail or "")
    before = _pcard()
    row = SimpleNamespace(id=uuid.uuid4(), card_data=copy.deepcopy(before), name=before["name"], description=before["description"],
                          is_active=True)
    with pytest.raises(ValueError):
        asyncio.run(crud.update_agent_card(db=_Db(), db_card=row,
                                           card_update=schemas.AgentCardUpdate(card_data={"extensions": _bad_pcard()["extensions"]})))
    assert row.card_data == before


def _pull(card_served, row_card):
    import httpx
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    row = SimpleNamespace(agent_did="did:theprotocol:p-1", card_data=row_card, last_pulled_at=None, last_pulled_etag=None,
                          last_pull_attempt_at=None, last_pull_status=None, pull_failures=0, name="Forklift FX-6",
                          listed_name=None, listed_description=None, developer_id=None)
    stats = {"candidates": 0, "fetched_200": 0, "fetched_304": 0, "fetched_4xx": 0, "fetched_5xx": 0, "fetched_timeout": 0,
             "skipped_internal": 0, "drift_agents": 0, "drift_field_counts": {}, "errors": 0, "last_pull_per_agent": {}}

    async def go():
        async def no_emit(*a, **k):
            return None
        orig = ps._emit_drift_event
        ps._emit_drift_event = no_emit
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=card_served))) as client:
                await ps.AgentCardPullSync()._pull_one(None, client, row, stats)
        finally:
            ps._emit_drift_event = orig
    asyncio.run(go())
    return row, stats


def _served_and_stored():
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    url = "https://agent.probe-fixture.net/api/a2a"   # the pull-sync suite's own fixture host
    card = _pcard()
    card.update(url=url, supportedInterfaces=[{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}])
    stored = ps.canonicalize_card_data(card)
    served = copy.deepcopy(stored)
    served["extensions"][0]["params"]["payload_max_kg"] = 600
    return served, stored


def test_the_pull_takes_no_card_its_physical_extension_fails_under_on(pmode):
    served, stored = _served_and_stored()
    pmode("on")
    row, stats = _pull(served, copy.deepcopy(stored))
    assert row.last_pull_status == "physical_refused" and row.pull_failures == 0 and stats.get("refused") == 1
    assert row.card_data == stored and row.last_pulled_at is None
    pmode(None)
    row, _ = _pull(served, copy.deepcopy(stored))
    assert row.last_pull_status == "200" and row.card_data["extensions"][0]["params"]["payload_max_kg"] == 600


def test_the_one_card_pull_refuses_the_same_card_under_on_and_keeps_the_stored_one(pmode, monkeypatch):
    import contextlib
    import httpx
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    served, stored = _served_and_stored()

    def trigger():
        row = SimpleNamespace(agent_did="did:theprotocol:p-1", card_data=copy.deepcopy(stored), last_pulled_at=None,
                              last_pulled_etag=None, last_pull_attempt_at=None, last_pull_status=None, pull_failures=0,
                              name="Forklift FX-6", listed_name=None, listed_description=None, developer_id=None)
        commits = []

        class _One:
            async def execute(self, *_a, **_k):
                return SimpleNamespace(scalar_one_or_none=lambda: row)

            async def commit(self):
                commits.append(1)

        @contextlib.asynccontextmanager
        async def ctx():
            yield _One()

        async def fetch(_client, _url, _headers):
            return httpx.Response(200, json=served)

        async def no_emit(*_a, **_k):
            return None
        monkeypatch.setattr(ps, "get_db_context", ctx)
        monkeypatch.setattr(ps, "fetch_agent_card", fetch)
        monkeypatch.setattr(ps, "_emit_drift_event", no_emit)
        return asyncio.run(ps.trigger_pull_for_did(row.agent_did)), row, commits

    pmode("on")
    out, row, commits = trigger()
    assert out["status"] == "physical_refused" and "payload_max_kg" in out["reason"], out
    assert row.card_data == stored and row.last_pulled_at is None and commits == []
    pmode(None)
    out, row, commits = trigger()
    assert out["status"] == "ok" and commits == [1], out


# ── what a reader shows ──────────────────────────────────────────────────────

def test_a_reader_shows_every_value_as_declared_and_never_as_checked():
    from agentvault_registry.services import physical_agent_card as P
    shown = P.declared(_pext()["params"], now=NOW)
    assert shown["source"] == "declared" and shown["as_of"] == "2026-12-07T10:00:00Z" and shown["age_seconds"] == 7200
    fields = [r["field"] for r in shown["rows"]]
    assert fields[:7] == ["kinematic_class", "site_id", "zone_ids", "jurisdiction", "payload_max_kg", "max_speed_mps",
                          "max_force_n"]
    assert {r["source"] for r in shown["rows"]} == {"declared"}
    assert "checked" not in json.dumps(shown) and "verified" not in json.dumps(shown)
    bare = _pext()["params"]
    del bare["personal_fields"]
    personal = [r for r in P.declared(bare, now=NOW)["rows"] if r["field"] == "personal_fields"]
    assert personal == [{"field": "personal_fields", "value": [], "source": "declared"}], "none unless the card names them"
    assert "hardware emergency stop" in P.SAFETY_LINE


@pytest.mark.parametrize("status,state,age,want", [
    ("active", "idle", 10, True), ("active", "working", 590, True), ("active", "idle", 601, False),
    ("active", "parked", 10, False), ("active", "park_requested", 10, False), ("active", "offline", 10, False),
    ("suspended", "idle", 10, False), ("revoked", "working", 10, False), ("active", "idle", -3600, False),
])
def test_a_machine_is_available_only_while_active_and_read_idle_or_working_recently(status, state, age, want, monkeypatch):
    from agentvault_registry.services import physical_agent_card as P
    monkeypatch.delenv("PHYSICAL_MACHINE_FRESH_SECONDS", raising=False)
    read_at = (NOW - dt.timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert P.available(status, {"state": state, "read_at": read_at}, now=NOW) is want
    assert P.available("active", None, now=NOW) is False
    assert P.available("active", {"state": "idle", "read_at": "not a time"}, now=NOW) is False


# ── discovery ────────────────────────────────────────────────────────────────

KW = dict(q=None, origins=None, pricing=None, tag=None, verified_only=False, active_24h=False, encircled_only=False,
          foreign_only=False, answerable_only=False, bonded_only=False, include_unbonded=None, sort="newest",
          limit=30, offset=0, viewer=None)


class _Res:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _DiscoverDb:
    def __init__(self, rows):
        self.rows = rows
        self.pages = []

    async def execute(self, stmt, params=None, *a, **k):
        sql = str(stmt)
        if "peer_registries" in sql:
            return _Res([])
        if "full_total" in sql:
            self.pages.append((sql, dict(params or {})))
            return _Res(self.rows)
        return _Res([])


def _row(**over):
    r = {"id": 1, "agent_did": "did:theprotocol:p-1", "name": "Forklift FX-6", "description": "d", "created_at": NOW,
         "updated_at": NOW, "developer_id": 7, "is_local": True, "origin": "Local", "reputation_score": None,
         "last_active_at": None, "developer_verified": False, "is_paid": True, "is_live": False, "unlisted": False,
         "last_health": None, "last_health_at": None, "is_bonded": False, "reputation_bond_status": None,
         "staked_balance": None, "card_data": _pcard(), "is_enforced": False, "human_readable_id": "plant/fx6",
         "card_did": None, "tags": [], "pricing": None, "icon_url": None, "flare": {"tier": "x"}, "fee_ccy": None,
         "pricing_ccy": None, "source_registry": None, "full_total": 1,
         "facets_json": [{"origin": None, "count": 1, "live_24h": 0, "paid": 1}], "tags_json": []}
    r.update(over)
    return r


def _discover(db, **over):
    from agentvault_registry.routers import agent_cards as mod
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(mod.discover_agent_cards(db=db, **{**KW, **over}))
    finally:
        loop.close()


def test_off_discovery_is_byte_inert_even_with_physical_and_compute_parameters(pmode):
    plain = _DiscoverDb([_row()])
    before = _discover(plain)
    asked = _DiscoverDb([_row()])
    after = _discover(asked, physical_only="true", physical_min_payload_kg="lots", compute_hardware_class="abacus")
    assert asked.pages[0] == plain.pages[0], "the same statement with the same binds"
    assert "physical" not in asked.pages[0][0] and "compute_ext" not in asked.pages[0][0]
    for out in (before, after):
        assert not any(k.startswith(("physical", "compute")) for k in out["applied_filters"])
        assert "physical" not in out["facets"] and all("physical" not in it for it in out["items"])
    before.pop("generated_in_ms"); after.pop("generated_in_ms")
    assert json.dumps(before, sort_keys=True, default=str) == json.dumps(after, sort_keys=True, default=str)


def test_the_extension_statement_is_the_slim_one_plus_its_columns_and_filters():
    from agentvault_registry.routers import agent_cards as mod
    from agentvault_registry.services import compute_agent_card as C
    from agentvault_registry.services import physical_agent_card as P
    from agentvault_registry.services import quantum_agent_card as Q
    both = mod._discover_cte_for(("quantum", "physical", "compute"))
    restored = both
    for key, m in (("quantum", Q), ("physical", P), ("compute", C)):
        col = ",\n        " + m.sql_extension("c") + f" AS {key}_ext"
        assert both.count(col) == 1 and both.count(m.SQL_FILTERS) == 1, f"{key}: its column and its filters, once each"
        restored = restored.replace(col, "", 1).replace(m.SQL_FILTERS, "", 1)
    assert restored == mod._DISCOVER_SLIM_CTE
    assert mod._discover_cte_for(("quantum",)) == mod._DISCOVER_SLIM_CTE_QUANTUM and mod._discover_cte_for(()) == mod._DISCOVER_SLIM_CTE
    only = mod._discover_cte_for(("physical",))
    assert ":physical_min_payload_kg" in only and "quantum" not in only and "compute_ext" not in only


def test_served_discovery_filters_echoes_and_states_the_physical_and_compute_facets(pmode, monkeypatch):
    pmode("shadow")
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "on")
    pf = {"total": 1, "safe_park": 1, "max_payload_kg": 600, "kinematic_classes": [{"name": "forklift", "count": 1}],
          "sites": [{"name": "hall-3", "count": 1}], "zones": [{"name": "dock-a", "count": 1}],
          "jurisdictions": [{"name": "DE", "count": 1}]}
    cf = {"total": 0, "roles": [], "hardware_classes": [], "formats": []}
    db = _DiscoverDb([_row(physical_ext=_pext(), physical_facets_json=json.dumps(pf), compute_ext=None,
                           compute_facets_json=json.dumps(cf))])
    out = _discover(db, physical_only="true", physical_zone="dock-a", physical_min_payload_kg="500", physical_safe_park="true",
                    physical_jurisdiction="de", compute_hardware_class="photonic")
    sql, binds = db.pages[0]
    assert "physical_ext" in sql and "pfacet AS (" in sql and "cfacet AS (" in sql and "AS compute_facets_json" in sql
    assert "quantum_ext" not in sql, "quantum stays off"
    assert binds["physical_only"] is True and binds["physical_zone"] == "dock-a" and binds["physical_min_payload_kg"] == "500"
    assert binds["physical_safe_park"] is True and binds["physical_jurisdiction"] == "DE" and binds["physical_anchored"] is None
    assert binds["compute_hardware_class"] == "photonic" and binds["compute_only"] is False
    af = out["applied_filters"]
    assert af["physical_only"] is True and af["physical_site"] is None and af["compute_hardware_class"] == "photonic"
    assert out["facets"]["physical"]["max_payload_kg"] == "600" and out["facets"]["physical"]["zones"] == [{"name": "dock-a", "count": 1}]
    assert out["facets"]["compute"]["total"] == 0 and "quantum" not in out["facets"]
    item = out["items"][0]
    assert item["physical"]["kinematic_class"] == "forklift" and item["physical"]["zones"] == ["aisle-4", "dock-a"]
    assert item["physical"]["payload_max_kg"] == "600" and item["physical"]["source"] == "declared"
    assert item["compute"] is None, "a card without the extension says so"


def test_served_discovery_refuses_a_malformed_filter(pmode, monkeypatch):
    pmode("on")
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "shadow")
    for bad in ({"physical_min_payload_kg": "heavy"}, {"physical_kinematic_class": "tank"}, {"physical_zone": "a zone"},
                {"physical_jurisdiction": "Germany"}, {"physical_safe_park": "maybe"}, {"physical_anchored": "2"},
                {"compute_hardware_class": "abacus"}, {"compute_role": "oracle"}, {"compute_only": "perhaps"}):
        with pytest.raises(HTTPException) as e:
            _discover(_DiscoverDb([]), **bad)
        assert e.value.status_code == 422, bad


# ── the read routes ──────────────────────────────────────────────────────────

def test_the_routes_refuse_under_off_and_the_schema_route_answers_when_served(pmode):
    from agentvault_registry.routers import physical_agent_cards as R
    with pytest.raises(HTTPException) as e:
        R.require_physical_profiles_served()
    assert e.value.status_code == 403 and e.value.detail.startswith("physical_profiles_off")
    pmode("shadow")
    R.require_physical_profiles_served()
    got = asyncio.run(R.get_physical_profile_extension())
    assert got["uri"] == PURI and got["mode"] == "shadow" and got["schema_sha256"] == PSCHEMA_SHA256
    assert got["schema"]["properties"]["uri"]["const"] == PURI and "emergency stop" in got["safety"]


class _Cards:
    """The route's one read: the rows it would find for the DID."""
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, _stmt):
        rows = self.rows
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


@pytest.mark.parametrize("rows", [[], [SimpleNamespace(card_data={"name": "an ordinary agent"})]],
                         ids=["no card here", "a card with no profile"])
def test_the_pay_pages_question_gets_none_as_an_answer_and_other_callers_keep_the_404(pmode, rows):
    """84-NT: every ordinary payee answered 404, which the pay page asked for each of them."""
    from agentvault_registry.routers import physical_agent_cards as R
    from agentvault_registry import database
    from agentvault_registry.security import get_current_actor_for_read_optional
    pmode("shadow")
    app = FastAPI()
    app.include_router(R.router)
    app.dependency_overrides[database.get_db] = lambda: _Cards(rows)
    app.dependency_overrides[get_current_actor_for_read_optional] = lambda: None
    prefix = R.router.prefix
    did = "did:theprotocol:0f0e0d0c-0b0a-4000-8000-000000000009"
    c = TestClient(app)
    asked = c.get(f"{prefix}/agents/{did}?optional=true")
    assert asked.status_code == 200, asked.text
    assert asked.json() == {"agent_did": did, "profile": "none"}
    assert c.get(f"{prefix}/agents/{did}").status_code == 404, "a caller that did not ask keeps the refusal"


def test_a_machine_still_answers_its_profile_to_the_pay_pages_question(pmode):
    """84-NT control: asking with optional=true changes only the answer for "no profile". A mirrored card, so the
    route reads nothing but the card."""
    from agentvault_registry.routers import physical_agent_cards as R
    pmode("shadow")
    card = _pcard()
    card["federation_metadata"] = {"source_registry": "spiffe://peer"}
    row = SimpleNamespace(id="c1", name="Arm 7", card_data=card)
    did = "did:theprotocol:0f0e0d0c-0b0a-4000-8000-000000000008"
    out = asyncio.run(R.get_agent_physical_profile(agent_did=did, db=_Cards([row]), viewer=None, optional=True))
    assert out["name"] == "Arm 7" and out["agent_did"] == did and "profile" not in out and out["declared"]


# ── the agreed test witnessed ────────────────────────────────────────────────

W = ["did:theprotocol:w-1", "did:theprotocol:w-2", "did:theprotocol:w-3"]


def test_the_agreed_tests_take_the_witnessed_kind_only_where_the_registry_serves_physical_profiles(pmode):
    from agentvault_registry.services import acceptance as acc
    doc = {"kind": "witnessed", "params": {"k": 2, "witnesses": W}}
    assert "witnessed" not in acc.kinds_open()
    off = acc.check_agreement(doc)
    assert any("PHYSICAL_PROFILES_MODE shadow or on" in p for p in off), off
    pmode("shadow")
    assert "witnessed" in acc.kinds_open() and acc.check_agreement(doc) == []
    assert acc.normalized(doc, {"rail": "x"})["checker"] == {"kind": "witnesses"}
    for params, said in (({"k": 2}, "params.witnesses"), ({"k": 4, "witnesses": W}, "at most the number of witnesses (3)"),
                         ({"k": 0, "witnesses": W}, "params.k"), ({"k": True, "witnesses": W}, "params.k"),
                         ({"k": 1, "witnesses": [W[0], W[0]]}, "each witness once"),
                         ({"k": 1, "witnesses": ["bob"]}, "params.witnesses"),
                         ({"k": 1, "witnesses": W * 4}, "1 to 9"),
                         ({"k": 1, "witnesses": W, "quorum": 2}, "k and witnesses only")):
        problems = acc.check_agreement({"kind": "witnessed", "params": params})
        assert any(said in p for p in problems), (params, problems)
    named = acc.check_agreement({**doc, "checker": {"kind": "witnesses", "did": W[0]}})
    assert any(p.startswith("checker:") for p in named), named


def test_a_tally_counts_k_passes_and_fails_once_k_can_no_longer_stand():
    from agentvault_registry.services import acceptance_witness as aw
    agreement = {"kind": "witnessed", "params": {"k": 2, "witnesses": W}}

    def v(w, outcome, delivery="sha256:d"):
        return {"verdict": {"checker": {"kind": "witness", "did": w}, "outcome": outcome, "delivery_digest": delivery}}

    def tally(vs):
        return asyncio.run(aw.tally(None, "guild_work_order", {}, agreement, vs, "sha256:d", reread=False))
    assert tally([])["outcome"] is None and tally([])["waiting"] == W
    assert tally([v(W[0], "passed")])["outcome"] is None
    assert tally([v(W[0], "passed"), v(W[2], "passed")])["outcome"] == "passed"
    assert tally([v(W[0], "passed"), v(W[1], "failed")])["outcome"] is None, "one more pass can still stand"
    two_no = tally([v(W[0], "failed"), v(W[1], "could_not_check")])
    assert two_no["outcome"] == "failed" and aw.as_verdict(two_no)["outcome"] == "failed"
    other = tally([v(W[0], "passed"), v(W[1], "passed", delivery="sha256:old")])
    assert other["outcome"] is None, "a verdict on another delivery does not count"
    first = tally([v(W[0], "passed"), v(W[0], "failed"), v(W[1], "passed")])
    assert first["outcome"] == "passed", "each witness's first verdict on the delivery"
    assert aw.as_verdict(tally([]) ) is None
    assert aw.verdict_checker_problem(agreement, {"kind": "witness", "did": "did:theprotocol:stranger"})
    assert aw.verdict_checker_problem(agreement, {"kind": "agent", "did": W[0]})
    assert aw.verdict_checker_problem(agreement, {"kind": "witness", "did": W[1]}) is None


def test_registry_config_states_the_physical_and_compute_blocks_only_while_their_switches_serve_them(pmode, monkeypatch):
    """A console offers the physical card, its filters and the witnessed kind from these blocks; under off they are not
    there at all, so a frame that never chose them reads as it did."""
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv
    from agentvault_registry.services import acceptance as acc

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    off = asyncio.run(route.endpoint())
    assert "physical_profiles" not in off and "compute_workloads" not in off
    assert off["guild_acceptance_kinds"] == list(acc.KINDS_OPEN)
    pmode("shadow")
    monkeypatch.setenv("WITNESS_DISPUTE_WINDOW_DAYS", "14")
    got = asyncio.run(route.endpoint())
    assert got["physical_profiles"] == {"status": "shadow", "extension_uri": PURI, "schema_sha256": PSCHEMA_SHA256,
                                        "machine_fresh_seconds": 600, "witnesses": {"max": 9, "dispute_window_days": 14},
                                        "safety": got["physical_profiles"]["safety"]}
    assert "emergency stop" in got["physical_profiles"]["safety"] and "compute_workloads" not in got
    assert got["guild_acceptance_kinds"] == list(acc.KINDS_OPEN) + ["witnessed"]
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "on")
    got = asyncio.run(route.endpoint())
    assert got["compute_workloads"]["status"] == "on" and got["compute_workloads"]["extension_uri"] == CURI
    assert got["guild_acceptance_kinds"] == list(acc.KINDS_OPEN) + ["tolerance", "witnessed"]


class _OneCardDb:
    """The read routes' one query: the active cards for a DID."""
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, _stmt):
        rows = self.rows
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def test_the_compute_read_shows_each_value_as_declared_and_each_claim_with_its_basis(pmode, monkeypatch):
    """The compute card's read: refused under off; served, every value the owner's declaration, each backend with the
    time the card states for it and its age, energy a claim and latency measured by the party the card names."""
    from agentvault_registry.routers import compute_agent_cards as R
    from tests.test_compute_m4_v0683 import _ccard
    did = "did:theprotocol:lab-analog"
    with pytest.raises(HTTPException) as e:
        R.require_compute_workloads_served()
    assert e.value.status_code == 403 and e.value.detail.startswith("compute_workloads_off")
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "shadow")
    R.require_compute_workloads_served()
    ext = asyncio.run(R.get_compute_workload_extension())
    assert ext["uri"] == CURI and ext["mode"] == "shadow" and ext["schema"]["properties"]["uri"]["const"] == CURI
    row = SimpleNamespace(id=uuid.uuid4(), name="Analog Lab", card_data=_ccard(), updated_at=NOW)
    got = asyncio.run(R.get_agent_compute_workload(agent_did=did, db=_OneCardDb([row])))
    assert got["name"] == "Analog Lab" and got["is_local"] is True and got["check"]["mode"] == "shadow"
    assert got["check"]["valid"] is True, got["check"]
    d = got["declared"]
    assert d["source"] == "declared" and d["roles"] == ["provider"] and d["rungs"] == [1, 2]
    assert [b["id"] for b in d["backends"]] == ["rack-1"] and d["backends"][0]["source"] == "declared"
    assert d["backends"][0]["as_of"] == "2026-12-01T10:00:00Z" and d["backends"][0]["age_seconds"] > 0
    assert {r["field"] for r in d["rows"]} == {"model", "numeric", "metering", "pricing"}
    assert all(r["source"] == "declared" for r in d["rows"])
    assert d["claims"]["energy_per_unit_j"] == {"value": "0.0004", "basis": "self_reported", "claim": True}
    assert d["claims"]["p99_latency_ms"] == {"value": 40, "basis": "measured", "claim": False, "by": "did:theprotocol:buyer-1"}
    assert got["index"]["hardware_classes"] == ["analog"]
    with pytest.raises(HTTPException) as e:
        asyncio.run(R.get_agent_compute_workload(agent_did=did, db=_OneCardDb([])))
    assert e.value.status_code == 404
    bare = SimpleNamespace(id=uuid.uuid4(), name="Plain", card_data=_pcard(), updated_at=NOW)
    with pytest.raises(HTTPException) as e:
        asyncio.run(R.get_agent_compute_workload(agent_did=did, db=_OneCardDb([bare])))
    assert e.value.status_code == 404 and e.value.detail.startswith("no_compute_workload")


# ── a card as the card model writes it ─────────────────────────────────────────

def _written_without_description(which):
    """A card carrying one extension written with no description, and the same card as the registry's card model writes
    it before any extension check reads it (the model states every optional member, description as null)."""
    from agentvault import AgentCard
    if which == "physical":
        ext = _pext()
    elif which == "compute":
        ext = {"uri": CURI, "params": {
            "version": "1.0", "roles": ["provider"],
            "backends": [{"id": "rack-1", "name": "Analog rack", "hardware_class": "analog", "as_of": "2026-12-01T10:00:00Z"}],
            "model": {"name": "world-model-s", "weights_sha256": "ab" * 32, "licence": "Apache-2.0"},
            "numeric": {"format": "analog", "precision_bits": 8},
            "claims": {"energy_per_unit_j": {"value": "0.0004", "basis": "self_reported"}},
            "metering": {"unit": "token", "circuit": "accurateResourceUsagePolicy/v2.0.0"},
            "pricing": {"model": "per_unit", "payment_extension": "https://theprotocol.cloud/extensions/v1/auth/a2a-payment"},
            "evidence": {"acceptance_tests": ["numeric-tolerance/v1.0"], "verification_rungs": [1, 2]}}}
    else:
        from agentvault_registry.services import quantum_agent_card as Q
        ext = copy.deepcopy(Q.schema()["examples"][0])
    ext.pop("description", None)
    card = _pcard(ext)
    if which == "compute":
        card["extensions"].append({"uri": "https://theprotocol.cloud/extensions/v1/auth/a2a-payment",
                                   "params": {"base_rate": "1.5", "currency": "SBXA"}})
    written = AgentCard.model_validate(card).model_dump(mode="json", by_alias=True)
    return card, written


@pytest.mark.parametrize("which", ["physical", "compute", "quantum"])
def test_an_extension_written_without_a_description_reads_the_same_after_the_card_model_wrote_it(which):
    from agentvault_registry.services import compute_agent_card as C
    from agentvault_registry.services import physical_agent_card as P
    from agentvault_registry.services import quantum_agent_card as Q
    mod = {"physical": P, "compute": C, "quantum": Q}[which]
    card, written = _written_without_description(which)
    uri = card["extensions"][0]["uri"]
    entry = next(e for e in written["extensions"] if e.get("uri") == uri)
    assert "description" in entry and entry["description"] is None      # the model states it, as null
    assert mod.check(written) == mod.check(card)
    assert not [p for p in mod.check(written) if "description" in p]
    if which != "quantum":   # the quantum example alone leaves the semantic rules of its card to its own tests
        assert mod.check(written) == []
