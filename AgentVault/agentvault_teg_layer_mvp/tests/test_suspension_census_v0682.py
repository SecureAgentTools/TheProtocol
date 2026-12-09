"""V0682 82-S1 (F2): every value route of this TEG is classified for the suspension check, every route that takes a
named agent's units elsewhere asks it, and the check fails closed on its own.

core/suspension.py names three classes (CHECKED, EXEMPT with a reason, NO_AGENT_DEBIT with a reason); together they must
be exactly the ledger gate's value routes (core/ledger_gate STARTING, FINISHING, IN_HANDLER), so a new value route
cannot arrive unclassified. Each CHECKED route's handler must call the check. The old check
(AgentCRUD.is_agent_suspended, which read "not suspended" when it could not read) is asked by no route. RED on
v0681/cut3 (3ccdaaf61): there is no core/suspension.
"""
from __future__ import annotations

import ast
import inspect
import json
import os
import pathlib
import textwrap
from datetime import datetime, timezone

import pytest

for _k, _v in (("AVTP_SYSTEM_API_KEY", "x" * 40), ("TEG_TOKEN_SIGNING_KEY", "y" * 64)):
    os.environ.setdefault(_k, _v)  # the two secrets Settings refuses to start without (dummies, as CI's)

from teg_core_service.core import ledger_gate as lg  # noqa: E402
from teg_core_service.core import suspension as su  # noqa: E402
from teg_core_service.core.error_handling import TEGException  # noqa: E402

CHECK_CALLS = {"refuse_if_suspended", "refuse_if_suspended_async", "debit_refusal"}
API = pathlib.Path(__file__).resolve().parents[1] / "src" / "teg_core_service" / "api"


def _walk(routes, prefix=""):
    """(method, path, endpoint) of every route, through FastAPI's included-router wrappers."""
    for r in routes:
        orig = getattr(r, "original_router", None)
        if orig is not None:
            ctx = getattr(r, "include_context", None)
            yield from _walk(orig.routes, prefix + (getattr(ctx, "prefix", "") or ""))
            continue
        path, methods, endpoint = getattr(r, "path", None), getattr(r, "methods", None), getattr(r, "endpoint", None)
        if path and methods and endpoint:
            for m in methods:
                yield m.upper(), prefix + path, endpoint


def _endpoints():
    from teg_core_service.main import app
    from teg_core_service.api.cross_teg_router import router as cross_teg_router  # included in the lifespan
    from teg_core_service.api.v1 import endpoints_onboarding                      # mounted only behind its flag
    rows = (list(_walk(app.routes)) + list(_walk(cross_teg_router.routes))
            + list(_walk(endpoints_onboarding.router.routes, "/api/v1/onboarding")))
    return {(m, lg._norm(p)): fn for (m, p, fn) in rows}


def test_every_value_route_is_in_exactly_one_suspension_class():
    value = {(m, lg._norm(p)) for (m, p) in tuple(lg.STARTING) + tuple(lg.FINISHING) + tuple(lg.IN_HANDLER)}
    assert len(value) >= 40, f"the ledger gate lists only {len(value)} value routes: the census read is broken"
    seen = {}
    for name, cls in (("CHECKED", su.CHECKED), ("EXEMPT", su.EXEMPT), ("NO_AGENT_DEBIT", su.NO_AGENT_DEBIT)):
        for (m, p), why in cls.items():
            key = (m, lg._norm(p))
            assert key not in seen, f"{m} {p} is in {seen.get(key)} and {name}"
            assert (why or "").strip(), f"{m} {p} ({name}) names no reason"
            seen[key] = name
    missing, stale = sorted(value - set(seen)), sorted(set(seen) - value)
    assert not missing, f"value routes with no suspension class (does it take a named agent's units elsewhere?): {missing}"
    assert not stale, f"suspension classes naming a route that is no value route of the ledger gate: {stale}"


def test_every_checked_route_asks_the_check_in_its_handler():
    eps = _endpoints()
    for (m, p), who in su.CHECKED.items():
        fn = eps.get((m, lg._norm(p)))
        assert fn is not None, f"{m} {p} is not served"
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
        called = {getattr(n.func, "id", None) or getattr(n.func, "attr", None)
                  for n in ast.walk(tree) if isinstance(n, ast.Call)}
        assert called & CHECK_CALLS, f"{m} {p} ({fn.__name__}) never asks core/suspension for {who}"


def test_no_route_asks_the_old_check():
    hits = [f"{f.relative_to(API)}:{i}" for f in API.rglob("*.py")
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if "is_agent_suspended" in line]
    assert not hits, f"a route still asks AgentCRUD.is_agent_suspended: {hits}"


def _rec(until):
    return json.dumps({"reason": "r", "suspended_until": until})


def test_the_rule_on_its_own():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    assert su.suspension_state("active", _rec("2027-01-01T00:00:00+00:00"), now) is None
    assert su.suspension_state("inactive", None, now) is None
    assert su.suspension_state(None, None, now) is None
    for record in (None, "", "{", "not json", json.dumps({"reason": "no end"}), json.dumps(["x"]),
                   _rec("tomorrow")):
        got = su.suspension_state("suspended", record, now)
        assert got is not None and got["suspended_until"] is None, (record, got)     # fails closed, no end
    assert su.suspension_state("suspended", _rec("2026-12-06T00:00:00+00:00"), now)["reason"] == "r"
    assert su.suspension_state("suspended", _rec("2026-12-06T00:00:00"), now) is not None   # a naive end is UTC
    assert su.suspension_state("suspended", _rec("2026-12-05T11:59:59+00:00"), now) is None  # ended: no refusal
    assert su.suspension_state("suspended", _rec("2026-12-05T11:00:00"), now) is None


class _Broken:
    def query(self, *a, **k):
        raise RuntimeError("database gone")


def test_the_check_fails_closed_when_it_cannot_read():
    with pytest.raises(TEGException) as e:
        su.refuse_if_suspended(_Broken(), "did:theprotocol:x", "/api/v1/token/transfer")
    assert e.value.status_code == 503 and su.UNREADABLE_CODE in str(e.value.detail)
    assert "could not read" in (su.debit_refusal(_Broken(), "did:theprotocol:x", "/api/v1/token/transfer/bulk") or "")
