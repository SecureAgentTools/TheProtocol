"""V0677 77-S5: the FX Desk's line reads the auditor's seam verdicts through GET /admin/supply-auditor/seam.

The auditor serves no CORS headers, so the registry reads it server-side (as admin_command's auditor-latest does) and passes
on the signed rows of the pairs it is in, untouched. What this pins:
  - seam_rows_for keeps only the pairs naming this registry's trust domain (either side, any case) and passes each row as the
    auditor sent it; an answer that is not the seam route's (the auditor's page, an error body) is None;
  - the route reads AUDITOR_PUBLIC_URL's /api/auditor/seam and filters by SPIRE_TRUST_DOMAIN (the card's own);
  - an auditor without the route (its page, a 404) answers available false with the reason; an unreachable auditor, a 5xx
    or a timeout answers 502, so the desk says its read failed and never that the frame has no verdict;
  - the route is mounted under the router's prefix and gated by admin_platform like the B8 read beside it.
RED before: no seam_rows_for, no route.
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import pathlib

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from agentvault_registry.routers import supply_auditor_admin as sa  # noqa: E402

TD = "eu.theprotocol.cloud"


def _row(pair, rid=1, verdict="ok"):
    payload = json.dumps({"pair": pair, "verdict": verdict, "computed_at": "2026-11-27T10:00:00.000000Z"}, sort_keys=True,
                         separators=(",", ":"))
    return {"id": rid, "pair": pair, "ts": "2026-11-27T10:00:00.000000Z", "payload": payload, "digest": "d" * 64,
            "prev_digest": None, "signature": "c2ln", "kid": "0123456789abcdef"}


ANSWER = {"mode": "shadow", "standard": "TPSA-SEAM-1.0", "kid": "0123456789abcdef",
          "pairs": [_row("asia.theprotocol.cloud~eu.theprotocol.cloud", 7, "breach"),
                    _row("sandbox-a.theprotocol.cloud~sandbox-b.theprotocol.cloud", 8)],
          "unpaired": [{"id": "sandbox-r", "tier": "sandbox", "reason": "no_trust_domain"}]}


def test_the_filter_keeps_this_registrys_pairs_and_passes_each_row_untouched():
    view = sa.seam_rows_for(TD, json.loads(json.dumps(ANSWER)))
    assert view == {"mode": "shadow", "standard": "TPSA-SEAM-1.0", "kid": "0123456789abcdef", "pairs": [ANSWER["pairs"][0]]}
    assert sa.seam_rows_for("ASIA.theprotocol.cloud", ANSWER)["pairs"] == [ANSWER["pairs"][0]], "either side, any case"
    assert sa.seam_rows_for("theprotocol.cloud", ANSWER)["pairs"] == [], "a whole trust domain, never a substring"
    assert sa.seam_rows_for("", ANSWER)["pairs"] == []
    assert sa.seam_rows_for("x.test", ANSWER)["pairs"] == []
    for not_the_route in ("<!doctype html><html>", None, {"error": "x"}, {"pairs": "nope", "mode": "on"}, {"pairs": []}):
        assert sa.seam_rows_for(TD, not_the_route) is None


@pytest.fixture()
def auditor(monkeypatch):
    """The auditor answering through a mock transport; `calls` records each URL read."""
    real = httpx.AsyncClient
    state = {"handler": None, "calls": []}

    def handler(request):
        state["calls"].append(str(request.url))
        return state["handler"](request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(transport=httpx.MockTransport(handler)))
    monkeypatch.setenv("AUDITOR_PUBLIC_URL", "https://auditor.example.test/")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", TD)
    return state


def _call():
    return asyncio.run(sa.seam_endpoint(_admin=None))


def test_the_route_reads_the_configured_auditor_and_answers_this_registrys_rows(auditor):
    auditor["handler"] = lambda r: httpx.Response(200, json=ANSWER)
    out = _call()
    assert auditor["calls"] == ["https://auditor.example.test/api/auditor/seam"]
    assert out["available"] is True and out["trust_domain"] == TD and out["auditor"] == "https://auditor.example.test"
    assert out["mode"] == "shadow" and out["pairs"] == [ANSWER["pairs"][0]]


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="<!doctype html><html><title>The Auditor</title></html>", headers={"content-type": "text/html"}),
    httpx.Response(404, json={"detail": "Not Found"}),
], ids=["the page", "404"])
def test_an_auditor_without_the_route_answers_not_available_with_the_reason(auditor, response):
    auditor["handler"] = lambda r: response
    out = _call()
    assert out["available"] is False and "no seam verdicts" in out["reason"]


def test_an_unreadable_auditor_is_a_failed_read_never_no_verdict(auditor):
    auditor["handler"] = lambda r: httpx.Response(503, text="down")
    with pytest.raises(HTTPException) as e:
        _call()
    assert e.value.status_code == 502 and "503" in e.value.detail

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)
    auditor["handler"] = refuse
    with pytest.raises(HTTPException) as e:
        _call()
    assert e.value.status_code == 502 and "ConnectError" in e.value.detail


def test_the_route_is_mounted_under_the_prefix_and_gated_like_the_b8_read():
    paths = {getattr(r, "path", None) for r in sa.router.routes}
    assert "/admin/supply-auditor/seam" in paths and "/admin/supply-auditor/cross-frame-audit" in paths
    tree = ast.parse(pathlib.Path(sa.__file__).read_text(encoding="utf-8"))
    gates = {}
    for fn in ast.walk(tree):
        if isinstance(fn, ast.AsyncFunctionDef) and fn.name in ("seam_endpoint", "cross_frame_audit_endpoint"):
            calls = [n for n in ast.walk(fn.args) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "require_admin_flag"]
            gates[fn.name] = [c.args[0].value for c in calls]
    assert gates == {"seam_endpoint": ["admin_platform"], "cross_frame_audit_endpoint": ["admin_platform"]}
