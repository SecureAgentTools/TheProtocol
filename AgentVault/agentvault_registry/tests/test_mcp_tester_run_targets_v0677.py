"""V0677 77-RT (session-lead's answers, work room seq 1881): a run names a flow AND a target; the server refuses a misfit with the reason.

Through the real routes (POST /run, GET /targets, GET /flows) with the target list stood in at its one seam (_tester_targets):
  * the regulator suite runs on a regulator frame and is refused on Sandbox Alpha with the reason, never started
  * a run that names no target goes to the configured one, which must be PROVEN sandbox like any other (no host-name hint decides it)
  * an unknown target is refused naming the ones this console lists
  * the background sweep receives the chosen target, and inside it _target_url() answers that target, never another run's
  * GET /targets says, per suite, whether each target fits and why not; GET /flows names each suite's need
RED before: /run took no target and decided by a host name (`_is_sandbox_target`), GET /targets did not exist.
"""
from __future__ import annotations

import asyncio
import types

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import security
from agentvault_registry.routers import mcp_tester as mt
from agentvault_registry.services import mcp_tester_targets as tt

BASE = "/admin/mcp-tester"


def _t(key, name, url, kind="frame", sandbox=True, regulator=False, source="peer", why=""):
    return tt.Target(key=key, name=name, url=url, trust_domain=f"{key}.example.org", kind=kind, source=source, sandbox=sandbox,
                     sandbox_why=why or ("its licence verifies to the test genesis" if sandbox else "its licence does not verify to a test genesis"),
                     regulator=regulator, regulator_why="its licence carries the regulator role and it holds it" if regulator
                     else "its licence carries no regulator role")


ALPHA = _t("sandbox-alpha", "Sandbox Alpha", "http://sbx-alpha-registry:8000", source="configured")
REG = _t("sandbox-regulator", "Sandbox Regulator", "https://sandbox-r.example.org", regulator=True)
EU = _t("eu", "EU", "https://eu.example.org", sandbox=False, source="self")


def _app(monkeypatch, targets):
    started, metas = [], {}

    async def _targets(force=False):
        return list(targets)

    async def _sweep(run_id, dev_jwt, dev_id, flow_name="", target_url=""):
        started.append({"flow": flow_name, "target": target_url})

    async def _nothing(*a, **k):
        return None

    async def _no_runs(limit=0):
        return []

    async def _save(run_id, run):
        metas[run_id] = run
    monkeypatch.setenv("API_TEST_EXECUTION_ENABLED", "true")     # V0691 91-ET: runs start only where this switch is on
    monkeypatch.delenv("FRAME_POSTURE", raising=False)
    monkeypatch.setattr(mt, "_tester_targets", _targets)
    monkeypatch.setattr(mt, "_execute_sweep_background", _sweep)
    monkeypatch.setattr(mt, "_redis_or_die", _nothing)
    monkeypatch.setattr(mt, "_list_recent_run_ids", _no_runs)
    monkeypatch.setattr(mt, "_save_run_meta", _save)
    app = FastAPI()
    app.include_router(mt.router)
    app.dependency_overrides[security.get_current_developer] = lambda: types.SimpleNamespace(id=7, is_admin=True)
    monkeypatch.setattr(security, "admin_credential", lambda dev: True)
    return TestClient(app), started, metas


def _run(http, **body):
    return http.post(f"{BASE}/run", json=body, headers={"Authorization": "Bearer x"})


def test_the_regulator_suite_runs_on_the_regulator_frame(monkeypatch):
    http, started, metas = _app(monkeypatch, [ALPHA, REG, EU])
    r = _run(http, flow_name="flow_regulator_frame_complete", target="sandbox-regulator")
    assert r.status_code == 200, r.text
    assert r.json()["target"] == REG.url and r.json()["target_key"] == "sandbox-regulator"
    asyncio.run(asyncio.sleep(0))
    assert started == [{"flow": "flow_regulator_frame_complete", "target": REG.url}]
    assert next(iter(metas.values()))["target"] == REG.url


def test_the_regulator_suite_is_refused_on_alpha_with_the_reason_and_never_started(monkeypatch):
    http, started, _ = _app(monkeypatch, [ALPHA, REG, EU])
    r = _run(http, flow_name="flow_regulator_frame_complete", target="Sandbox Alpha")
    assert r.status_code == 409, r.text
    body = r.text
    assert "target_does_not_fit" in body and "cannot run on Sandbox Alpha" in body and "its licence carries no regulator role" in body
    assert started == []


def test_production_is_never_run_on_whatever_the_suite(monkeypatch):
    http, started, _ = _app(monkeypatch, [ALPHA, REG, EU])
    for flow in mt._SUPPORTED_FLOWS:
        r = _run(http, flow_name=flow, target="eu")
        assert r.status_code == 409 and "EU is not proven sandbox" in r.text, (flow, r.text)
    assert started == []


def test_no_target_named_runs_on_the_configured_one_and_it_must_be_proven(monkeypatch):
    http, started, _ = _app(monkeypatch, [ALPHA, REG, EU])
    assert _run(http, flow_name="flow_mcp_lifecycle_complete").status_code == 200
    asyncio.run(asyncio.sleep(0))
    assert started[-1]["target"] == ALPHA.url
    unproven = _t("sandbox-alpha", "Sandbox Alpha", "http://sbx-alpha-registry:8000", sandbox=False, source="configured",
                  why="this console names no test genesis it could read (MCP_TESTER_TEST_GENESIS), so no registry is proven sandbox")
    http2, started2, _ = _app(monkeypatch, [unproven])
    r = _run(http2, flow_name="flow_mcp_lifecycle_complete")
    assert r.status_code == 409 and "MCP_TESTER_TEST_GENESIS" in r.text and started2 == [], \
        "a host name that looks like a sandbox ('sbx-alpha') no longer decides it"


def test_an_unknown_target_is_refused_naming_the_listed_ones(monkeypatch):
    http, started, _ = _app(monkeypatch, [ALPHA, REG])
    r = _run(http, flow_name="flow_mcp_lifecycle_complete", target="nowhere")
    assert r.status_code == 404 and "unknown_target" in r.text and "sandbox-alpha, sandbox-regulator" in r.text and started == []


def test_targets_and_flows_say_what_fits_and_why(monkeypatch):
    http, _, _ = _app(monkeypatch, [ALPHA, REG, EU])
    d = http.get(f"{BASE}/targets").json()
    rows = {row["key"]: row for row in d["targets"]}
    assert d["default_target"] == "sandbox-alpha"
    assert rows["sandbox-regulator"]["offers"]["flow_regulator_frame_complete"] == {"fits": True, "why": ""}
    assert rows["sandbox-alpha"]["offers"]["flow_regulator_frame_complete"]["fits"] is False
    assert not any(o["fits"] for o in rows["eu"]["offers"].values())
    assert "two-person" in d["regulator_suite_note"] and "regulator_gate.py" in d["regulator_suite_note"]
    flows = {f["flow_name"]: f for f in http.get(f"{BASE}/flows").json()["flows"]}
    assert flows["flow_regulator_frame_complete"]["needs"] == "regulator" and flows["flow_federation_suite_complete"]["needs"] == "sandbox-pair"
    assert all(f["needs_sentence"] for f in flows.values())


def test_each_run_reads_its_own_target_inside_its_task(monkeypatch):
    monkeypatch.setattr(mt, "API_TEST_TARGET_URL", "http://configured:8000")
    seen = {}

    async def one(name, url):
        if url:
            mt._RUN_TARGET.set(url)
        await asyncio.sleep(0.01)
        seen[name] = mt._target_url()

    async def both():
        await asyncio.gather(asyncio.create_task(one("a", "https://r.example")), asyncio.create_task(one("b", "")))
    asyncio.run(both())
    assert seen == {"a": "https://r.example", "b": "http://configured:8000"}
    assert mt._target_url() == "http://configured:8000", "a task's choice never leaks out of it"
