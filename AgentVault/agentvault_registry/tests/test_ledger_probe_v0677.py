"""V0677 77-HB1 (order gwo_58cfc7694a0f5618bc1fb112; DESIGN_2026-11-25_AGENT_REACHABILITY.md, part HB1): the ledger-write check has an event of
its own, so nothing needs an AgentHeartbeat to prove a store takes a write.

- POST /api/v1/admin/ledger-probe writes ONE LedgerProbe under a fresh key, straight to the store (never the outbox), behind admin_treasury,
  and says when the emitter saw its policy refuse it (the emitter answers true either way: only the store tells them apart);
- migration 0279 seeds its emission row first (registry only, never the TEG, skipped by the projection), and the catalog names it;
- the testers no longer expect a heartbeat event: the API tester's verifier expects LedgerProbe from the probe route and nothing from a
  heartbeat; the MCP tester's emission map does not list agentHeartbeat; the federation suite's agent lifecycle expects no AgentHeartbeat and
  its own test reads the probe out of the store.

The route function is driven with a recording double of the real emitter's signature (tests/_doubles.StrictEmitter)."""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import inspect
import pathlib
from types import SimpleNamespace

from agentvault_registry import event_emitter as EE
from agentvault_registry.core import event_catalog
from agentvault_registry.routers import admin_health as AH

from tests._doubles import StrictEmitter  # noqa: E402

PKG = pathlib.Path(AH.__file__).resolve().parents[1]
ALEMBIC = PKG.parents[1] / "alembic" / "versions"
ADMIN = SimpleNamespace(id=10, is_admin=True)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_the_probe_writes_one_ledger_probe_straight_to_the_store_under_a_fresh_key(monkeypatch):
    emitter = StrictEmitter()
    monkeypatch.setattr(EE, "get_event_emitter", lambda: emitter)
    a = _run(AH.ledger_probe({"note": "the roll's gate"}, current_developer=ADMIN))
    b = _run(AH.ledger_probe(None, current_developer=ADMIN))
    hits = emitter.of_type("LedgerProbe")
    assert len(hits) == 2 and not emitter.of_type("AgentHeartbeat")
    ev = hits[0]
    assert ev["_method"] == "emit" and ev["defer"] is False                    # never the outbox: a probe says what the store did now
    assert ev["idempotency_key"] == a["idempotency_key"] and ev["aggregate_id"] == a["aggregate_id"]
    assert ev["aggregate_type"] == "System" and ev["data"]["note"] == "the roll's gate" and ev["data"]["by_developer"] == 10
    assert a["idempotency_key"] != b["idempotency_key"] and a["idempotency_key"].startswith("ledger-probe-")
    assert a["event_type"] == "LedgerProbe" and a["emitter_answered"] is True and a["blocked_by_policy"] is False
    assert "store alone" in a["read_back"]


def test_a_policy_refusal_is_named_not_reported_as_a_write(monkeypatch):
    class _Blocking:
        async def emit(self, event_type, aggregate_id, data, aggregate_type="Agent", metadata=None, idempotency_key=None,
                       max_retries=3, defer=True, outcome=None):
            outcome.update({"blocked_by_policy": True, "retryable": False, "status": None, "error": None})
            return True                                                          # what the real emitter answers for a refusal
    assert list(inspect.signature(_Blocking.emit).parameters) == list(inspect.signature(EE.EventEmitter.emit).parameters)
    monkeypatch.setattr(EE, "get_event_emitter", lambda: _Blocking())
    out = _run(AH.ledger_probe(None, current_developer=ADMIN))
    assert out["emitter_answered"] is True and out["blocked_by_policy"] is True


def test_the_probe_is_an_admin_treasury_post():
    src = pathlib.Path(AH.__file__).read_text()
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.AsyncFunctionDef) and n.name == "ledger_probe")
    deps = [ast.unparse(d) for d in fn.args.defaults if "Security(" in ast.unparse(d)]
    assert deps == ["Security(security.require_admin_flag('admin_treasury'))"]
    routes = [r for r in AH.router.routes if getattr(r, "path", "") == "/admin/ledger-probe"]
    assert len(routes) == 1 and routes[0].methods == {"POST"}


def test_its_emission_row_comes_first_and_the_catalog_names_it():
    spec = importlib.util.spec_from_file_location("m0279", ALEMBIC / "0279_ledger_probe_policy.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.revision == "0279_ledger_probe_policy" and len(m.revision) <= 32
    assert m.EMISSION_POLICY_ROWS == {"LedgerProbe": (True, False, True)}    # registry yes, TEG never, skipped by the projection
    assert "LedgerProbe" in event_catalog.REGISTRY_EMITS
    assert "LedgerProbe" not in EE.BALANCE_MOVING_EVENT_TYPES                  # skipped by the projection, so it may never move a balance


def test_the_testers_no_longer_need_a_heartbeat_event():
    from agentvault_registry.api_tests import es_event_verifier as V
    m = next(v for k, v in vars(V).items() if isinstance(v, dict) and ("POST", "/admin/projection-snapshot") in v)
    assert ("POST", "/agents/heartbeat") not in m
    assert m[("POST", "/admin/ledger-probe")] == [{"event_type": "LedgerProbe"}]
    from agentvault_registry.routers import mcp_tester
    assert "agentHeartbeat" not in mcp_tester._EMIT_MAP
    assert all("AgentHeartbeat" not in v for v in mcp_tester._EMIT_MAP.values())
    fed = (PKG / "api_tests" / "federation_suite" / "tests" / "test_event_emission_matrix.py").read_text()
    tree = ast.parse(fed)
    names = [n.name for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)]
    assert "test_ledger_probe_reaches_the_store" in names
    life = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "test_agent_self_lifecycle_events")
    assert "AgentHeartbeat" not in ast.unparse(life)
    probe = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "test_ledger_probe_reaches_the_store")
    assert "/api/v1/admin/ledger-probe" in ast.unparse(probe) and "LedgerProbe" in ast.unparse(probe)
