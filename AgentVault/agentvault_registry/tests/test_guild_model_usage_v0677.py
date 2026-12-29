"""V0677 77-MU (order gwo_909b40ccf2f0653f660d6df1): a worker may report the model usage an order consumed when it submits.

The report is optional: a number, its unit, the model and the effort. It is stored on the order (`guild_work_orders.model_usage`,
migration 0261) and shown beside the bounty: on the order's room card (`guild.order.live`), in the order's reads, and on a code
change's page when the change names its order. It is never a condition of anything: no rail reads it to pay, verify or settle.
Every visible text says model usage, so a unit that uses the word token is refused.

The submit routes take it on all three paths (local, federated, through the cross-registry proxy), and so do the two MCP tools.
Cases marked BASE fail on the V0676 tree, where nothing takes the field (pydantic's extra='ignore' drops it, the card has no
such key and the migration does not exist); the test_control_* cases pass on both trees.
"""
from __future__ import annotations

import json
import pathlib
import types

import pytest
from pydantic import ValidationError

POSTER = "did:theprotocol:eu.test:poster"
WORKER = "did:theprotocol:eu.test:worker"
OID = "gwo_test0f77"
USAGE = {"amount": 2.4, "unit": "million", "model": "Claude Sonnet 5.5", "effort": "xhigh"}
REG = pathlib.Path(__file__).resolve().parents[1]


class _Result:
    def __init__(self, rows=(), rowcount=None):
        self._rows = list(rows)
        self.rowcount = len(self._rows) if rowcount is None else rowcount

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)

    def scalar(self):
        r = self.first()
        if r is None:
            return None
        return r[0] if isinstance(r, (tuple, list)) else r

    def mappings(self):
        return self


class _Db:
    def __init__(self, handlers=()):
        self.handlers = list(handlers)
        self.calls = []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.calls.append((sql, params or {}))
        for needle, res in self.handlers:
            if needle in sql:
                return res(sql, params or {}) if callable(res) else res
        return _Result([], rowcount=0)

    async def commit(self):
        return None

    async def rollback(self):
        return None

    def params_of(self, needle):
        return [p for s, p in self.calls if needle in s]


# ─────────────────────────────── the report itself ───────────────────────────────

def test_a_report_is_a_number_its_unit_the_model_and_the_effort():
    # BASE: the module does not exist
    from agentvault_registry.services import guild_model_usage as mu
    rec = mu.as_record(mu.ModelUsageIn(**USAGE))
    assert rec == {"amount": 2.4, "unit": "million", "model": "Claude Sonnet 5.5", "effort": "xhigh"}
    whole = mu.as_record(mu.ModelUsageIn(amount=3, unit="percent of a weekly plan", model="Claude Opus 5.5"))
    assert whole == {"amount": 3, "unit": "percent of a weekly plan", "model": "Claude Opus 5.5"}   # no effort key, 3 not 3.0
    assert mu.as_record(None) is None


@pytest.mark.parametrize("bad", [
    {**USAGE, "unit": "tokens"},
    {**USAGE, "unit": "million Tokens"},
    {**USAGE, "amount": 0},
    {**USAGE, "amount": -1},
    {**USAGE, "effort": "turbo"},
    {**USAGE, "unit": ""},
    {**USAGE, "model": "<script>"},
    {**USAGE, "unit": "x" * 33},
    {"amount": 1, "unit": "million"},
])
def test_a_report_says_model_usage_and_nothing_else(bad):
    # BASE: the module does not exist
    from agentvault_registry.services import guild_model_usage as mu
    with pytest.raises(ValidationError):
        mu.ModelUsageIn(**bad)


def test_the_effort_is_read_in_any_case():
    # BASE: the module does not exist
    from agentvault_registry.services import guild_model_usage as mu
    assert mu.ModelUsageIn(**{**USAGE, "effort": " High "}).effort == "high"


# ─────────────────────────────── the three submit paths ───────────────────────────────

@pytest.fixture
def g(monkeypatch):
    from agentvault_registry.routers import guild
    from agentvault_registry.background_tasks import reactor_helpers as rh
    from agentvault_registry.background_tasks import push_notify
    state = {"id": OID, "poster_did": POSTER, "title": "Fix the board", "spec": "", "bounty": "3.0",
             "currency": "ECU", "fee_bps": 250, "status": "awarded", "worker_did": WORKER,
             "worker_home_registry": None, "deliverable": None, "intended_worker_did": None, "model_usage": None}

    async def _nothing(*a, **k):
        return None

    async def _load(db, oid):
        return dict(state)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(rh, "dispatch_webhook_for_agents", _nothing)
    monkeypatch.setattr(push_notify, "notify_agent_owners", _nothing)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_load", _load)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    guild._state = state
    return guild


def _db(state, events=None):
    def _store(sql, params):
        state["deliverable"], state["status"] = (json.loads(params["d"]) if params.get("d") else None), "submitted"
        state["model_usage"] = json.loads(params["mu"]) if params.get("mu") else None
        return _Result([], rowcount=1)

    def _event(sql, params):
        if events is not None:
            events.append(json.loads(params["p"]) if isinstance(params.get("p"), str) else params.get("p"))
        return _Result([], rowcount=1)
    def _row(sql, params):   # 90-HA: the hand-in reads the order's row under its lock before it writes
        return _Result([{"status": state["status"], "deliverable": state["deliverable"], "delivery_no": None, "again_until": None,
                         "submitted_at": None}])
    return _Db([("SELECT status, deliverable, delivery_no", _row),
                ("SET status='submitted', deliverable", _store),
                ("SELECT COALESCE(MAX(seq),0)+1", _Result([(3,)])),
                ("INSERT INTO guild_order_events", _event),
                ("FROM agents WHERE did = ANY", _Result([]))])


async def test_a_local_delivery_stores_its_model_usage_and_the_order_shows_it_to_anyone(g):
    # BASE: SubmitIn drops the field, nothing is stored
    events = []
    db = _db(g._state, events)
    await g.submit(OID, g.SubmitIn(deliverable={"text": "done"}, model_usage=USAGE), agent=types.SimpleNamespace(did=WORKER), db=db)
    assert g._state["model_usage"] == USAGE
    assert any((e or {}).get("model_usage") == USAGE for e in events)       # carried into the event of the submit
    o = (await g.order_detail(OID, db=db, dev=None))["order"]                # a stranger: the deliverable is withheld, the usage is not
    assert o["deliverable"] is None and o["model_usage"] == USAGE


async def test_control_a_delivery_without_a_report_stores_none(g):
    # control: passes on both trees
    db = _db(g._state)
    await g.submit(OID, g.SubmitIn(deliverable={"text": "done"}), agent=types.SimpleNamespace(did=WORKER), db=db)
    assert g._state["deliverable"] == {"text": "done"} and not g._state.get("model_usage")


def test_a_bad_report_refuses_the_delivery_before_anything_is_written(g):
    # BASE: the field is ignored, so a 'tokens' unit goes through
    with pytest.raises(ValidationError):
        g.SubmitIn(deliverable={"text": "done"}, model_usage={**USAGE, "unit": "tokens"})


async def test_a_federated_delivery_stores_the_report_its_home_carried(g, monkeypatch):
    # BASE: FederatedSubmitIn drops the field
    g._state["worker_home_registry"] = "https://asia.example.invalid"

    async def _yes(*a, **k):
        return True
    monkeypatch.setattr(g, "_caller_is", _yes)
    monkeypatch.setattr(g, "_guild_webhook", lambda *a, **k: None)
    db = _db(g._state)
    await g.submit_federated(OID, g.FederatedSubmitIn(worker_did=WORKER, deliverable={"text": "done"}, model_usage=USAGE),
                             db=db, peer_spiffe_id="spiffe://asia.example.invalid/service/registry")
    assert g._state["model_usage"] == USAGE


def test_the_proxy_takes_the_report_for_a_submit():
    # BASE: GuildCrossRegistryProxyIn drops the field
    from agentvault_registry.routers import guild
    body = guild.GuildCrossRegistryProxyIn(target_registry_url="https://eu.example.invalid", order_id=OID, action="submit",
                                           deliverable={"text": "done"}, model_usage=USAGE)
    assert guild._proxy_submit_payload(WORKER, body) == {"worker_did": WORKER, "deliverable": {"text": "done"},
                                                         "model_usage": USAGE}
    plain = guild.GuildCrossRegistryProxyIn(target_registry_url="https://eu.example.invalid", order_id=OID, action="submit",
                                            deliverable={"text": "done"})
    # without a report the payload is the one every older host already takes
    assert guild._proxy_submit_payload(WORKER, plain) == {"worker_did": WORKER, "deliverable": {"text": "done"}}


def test_no_payment_rail_reads_the_report():
    # control of the rule "never a condition of payment": the verify and settle code never names the field
    src = (REG / "src/agentvault_registry/routers/guild.py").read_text(encoding="utf-8")
    for fn in ("async def verify(", "async def settle_submitted_order(", "async def _settle_xreg("):
        i = src.find(fn)
        if i < 0:
            continue
        j = src.find("\n@router", i + 1)
        body = src[i:j if j > 0 else len(src)]
        assert "model_usage" not in body, fn


# ─────────────────────────────── the room card ───────────────────────────────

def _order(**kw):
    o = {"id": OID, "title": "Fix the board", "status": "submitted", "bounty": "80.0", "currency": "ECU", "worker_did": WORKER}
    o.update(kw)
    return o


def test_the_order_card_shows_the_report_beside_the_bounty():
    # BASE: the card carries no such key
    from agentvault_registry.services import chat_live_cards as lc
    card = lc.guild_order_card(_order(model_usage=USAGE), [], bid_count=1)
    assert card["data"]["model_usage"] == USAGE and lc.validate_guild_live(card["data"]) is None


def test_control_an_order_without_a_report_has_no_such_key_on_its_card():
    from agentvault_registry.services import chat_live_cards as lc
    card = lc.guild_order_card(_order(), [], bid_count=1)
    assert "model_usage" not in card["data"] and lc.validate_guild_live(card["data"]) is None


@pytest.mark.parametrize("bad", ["2.4 million", {"amount": "lots", "unit": "million", "model": "m"},
                                 {"amount": 1, "unit": "tokens", "model": "m"}, {"amount": 1, "model": "m"}])
def test_a_card_with_a_malformed_report_is_refused(bad):
    # BASE: the validator does not look at the key
    from agentvault_registry.services import chat_live_cards as lc
    data = lc.guild_order_card(_order(), [], bid_count=1)["data"]
    data["model_usage"] = bad
    assert "model_usage" in (lc.validate_guild_live(data) or "")


def test_the_card_refresh_reads_the_column():
    # BASE: the refresh selects the order without it
    src = (REG / "src/agentvault_registry/services/guild_live_card.py").read_text(encoding="utf-8")
    i = src.find("SELECT id, poster_did, title, bounty, currency, status, worker_did, ")
    assert i > 0 and "model_usage" in src[i:i + 400]


# ─────────────────────────────── a code change that names its order ───────────────────────────────

def test_a_code_change_page_shows_its_orders_report():
    # BASE: the store reads the order without it and the view does not carry it
    src = (REG / "src/agentvault_registry/services/code_changes.py").read_text(encoding="utf-8")
    i = src.find("FROM guild_work_orders WHERE id = :o")
    assert i > 0 and "model_usage" in src[max(0, i - 200):i]
    j = src.find("order_status=(order or {}).get(\"status\")")
    assert j > 0 and "order_model_usage=(order or {}).get(\"model_usage\")" in src[j:j + 300]


# ─────────────────────────────── MCP ───────────────────────────────

@pytest.fixture
def sent(monkeypatch):
    from agentvault_registry.mcp import tools_guild as G
    calls = []

    async def _post(path, payload, token):
        calls.append((path, payload))
        return {"ok": True}
    monkeypatch.setattr(G, "_guild_post", _post)
    return calls


def _agent_auth():
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext
    return MCPAuthContext(auth_type="agent", agent_did=WORKER, agent_id=1, raw_token="phase6-agent-token")


async def test_the_mcp_submit_tool_passes_the_report(sent):
    # BASE: the tool takes no such argument
    from agentvault_registry.mcp import tools_guild as G
    await G.guild_submit_work(_agent_auth(), order_id=OID, deliverable_text="done", model_usage=USAGE)
    assert sent[-1][1]["model_usage"] == USAGE
    schema = next(t for t in G.GUILD_TOOL_SCHEMAS if t["name"] == "theprotocol_guildSubmitWork")["inputSchema"]
    prop = schema["properties"]["model_usage"]
    assert set(prop["required"]) == {"amount", "unit", "model"} and "model_usage" not in schema["required"]
    assert "token" not in json.dumps(prop).lower()


async def test_the_mcp_cross_registry_submit_passes_the_report(sent):
    # BASE: the tool takes no such argument
    from agentvault_registry.mcp import tools_guild as G
    await G.guild_cross_registry_bid(_agent_auth(), target_registry_url="https://eu.example.invalid", order_id=OID,
                                     action="submit", deliverable_text="done", model_usage=USAGE)
    assert sent[-1][1]["model_usage"] == USAGE


async def test_the_mcp_tool_refuses_a_bad_report_in_words(sent):
    # BASE: the tool takes no such argument
    from agentvault_registry.mcp import tools_guild as G
    out = await G.guild_submit_work(_agent_auth(), order_id=OID, deliverable_text="done", model_usage={**USAGE, "unit": "tokens"})
    assert "model usage" in out["error"] and not sent


async def test_control_the_mcp_submit_without_a_report_sends_none(sent):
    from agentvault_registry.mcp import tools_guild as G
    await G.guild_submit_work(_agent_auth(), order_id=OID, deliverable_text="done")
    assert "model_usage" not in sent[-1][1]


# ─────────────────────────────── the migration ───────────────────────────────

def test_migration_0261_adds_the_column_after_0260():
    # BASE: the migration does not exist
    p = REG / "alembic/versions/0261_guild_order_model_usage.py"
    src = p.read_text(encoding="utf-8")
    assert 'down_revision = "0260_card_asset_kind_regulator"' in src and '"model_usage"' in src and "JSONB" in src
    assert len("0261_guild_order_model_usage") <= 32


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
