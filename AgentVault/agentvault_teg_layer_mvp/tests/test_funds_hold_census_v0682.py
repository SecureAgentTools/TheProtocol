"""V0682 82-FH: the funds hold's census and rule on this TEG, without a database.

Every route that takes a named agent's units elsewhere (core/suspension's CHECKED and EXEMPT) is in the hold's CHECKED or
CORRECTIONS, and each CHECKED route's handler asks the hold check; a planted route whose handler does not ask it is named
by the same census. Only the correction (cross-teg/reverse-async) sets the correction mark, and only the drain into the
treasury passes an escalation mark. The hold's own routes move no value. The rule: what a debit may leave, the modes, the
lower of two modes, and off reading nothing.
RED before 82-FH: there is no core/funds_hold.
"""
from __future__ import annotations

import ast
import inspect
import os
import pathlib
import textwrap
from decimal import Decimal

import pytest

for _k, _v in (("AVTP_SYSTEM_API_KEY", "x" * 40), ("TEG_TOKEN_SIGNING_KEY", "y" * 64)):
    os.environ.setdefault(_k, _v)  # the two secrets Settings refuses to start without (dummies, as CI's)

from teg_core_service.core import funds_hold as fh  # noqa: E402
from teg_core_service.core import ledger_gate as lg  # noqa: E402
from teg_core_service.core.error_handling import TEGException  # noqa: E402

HOLD_CALLS = {"refuse_if_held", "refuse_if_held_async", "held_refusal", "check_drain"}
SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "teg_core_service"


def _walk(routes, prefix=""):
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
    from teg_core_service.api.cross_teg_router import router as cross_teg_router
    from teg_core_service.api.v1 import endpoints_onboarding
    rows = (list(_walk(app.routes)) + list(_walk(cross_teg_router.routes))
            + list(_walk(endpoints_onboarding.router.routes, "/api/v1/onboarding")))
    return {(m, lg._norm(p)): fn for (m, p, fn) in rows}


def _calls(fn):
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    return {getattr(n.func, "id", None) or getattr(n.func, "attr", None) for n in ast.walk(tree) if isinstance(n, ast.Call)}


def missing_checks(eps, checked):
    """The (method, path) of each route in `checked` whose handler is not served or does not ask the hold check."""
    out = []
    for (m, p) in checked:
        fn = eps.get((m, lg._norm(p)))
        if fn is None or not (_calls(fn) & HOLD_CALLS):
            out.append((m, p))
    return out


def test_every_debit_route_is_checked_or_a_named_correction():
    debit = {(m, lg._norm(p)) for (m, p) in fh.DEBIT_ROUTES}
    assert len(debit) >= 9, f"only {len(debit)} debit routes: the census read is broken"
    held = {(m, lg._norm(p)) for (m, p) in fh.CHECKED} | {(m, lg._norm(p)) for (m, p) in fh.CORRECTIONS}
    assert not set(fh.CHECKED) & set(fh.CORRECTIONS), "a route is both checked and a correction"
    assert held == debit, {"unclassified": sorted(debit - held), "not a debit route": sorted(held - debit)}
    assert all((why or "").strip() for why in list(fh.CHECKED.values()) + list(fh.CORRECTIONS.values()))
    assert set(fh.CORRECTIONS) == {("POST", "/api/v1/cross-teg/reverse-async")}
    assert ("POST", "/api/v1/admin/treasury/receive") in fh.CHECKED, "the drain passes a hold only by its escalation"


def test_every_checked_route_asks_the_hold_check():
    assert missing_checks(_endpoints(), fh.CHECKED) == []


def test_a_planted_route_without_the_check_is_named():
    eps = _endpoints()
    planted = ("POST", "/api/v1/admin/funds-holds/{hold_id}/release")   # served; moves nothing, asks nothing
    assert planted in eps
    assert missing_checks(eps, {**fh.CHECKED, planted: "planted"}) == [planted]
    assert missing_checks(eps, {("POST", "/api/v1/not/served"): "planted"}) == [("POST", "/api/v1/not/served")]


def _set_config_marks():
    """(file, function, mark value) of every set_config of the pass setting in the TEG's source."""
    hits = []
    for f in SRC.rglob("*.py"):
        if f.name == "funds_hold.py":
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for n in ast.walk(fn):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and fh.PASS_GUC in n.value:
                    hits.append((f.relative_to(SRC).as_posix(), fn.name, n.value))
    return hits


def test_only_the_correction_and_the_mover_set_the_pass_mark():
    hits = {(f, fn) for (f, fn, _v) in _set_config_marks()}
    assert hits == {("api/cross_teg_router.py", "reverse_async"), ("database/crud.py", "execute_transfer")}, hits
    rev = [v for (f, fn, v) in _set_config_marks() if fn == "reverse_async"]
    assert len(rev) == 1 and "'correction'" in rev[0], rev


def test_only_the_drain_passes_an_escalation_mark():
    users, forwards = [], []
    for f in SRC.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            for k in n.keywords:
                if k.arg != "funds_hold_mark":
                    continue
                if isinstance(k.value, ast.Name) and k.value.id == "funds_hold_mark":
                    forwards.append(f.relative_to(SRC).as_posix())   # passes its caller's mark on, adds none
                else:
                    users.append(f.relative_to(SRC).as_posix())
    assert users == ["api/v1/endpoints_treasury.py"], users
    # the transfer service a booted TEG uses (patch_transfer_service) hands the drain's mark to the base, nothing else does
    assert forwards == ["transfer_service_enhanced.py"], forwards
    from teg_core_service.api.v1 import endpoints_treasury as tr
    assert "check_drain" in _calls(tr.treasury_receive) and "funds_hold_mark" in inspect.getsource(tr.treasury_receive)


def test_the_hold_routes_move_no_value():
    ours = {(m, lg._norm(p)) for (m, p) in _endpoints() if "/funds-holds" in p and m in lg.WRITE_METHODS}
    assert ours == {("POST", "/api/v1/admin/funds-holds"), ("POST", "/api/v1/admin/funds-holds/{hold_id}/renew"),
                    ("POST", "/api/v1/admin/funds-holds/{hold_id}/release"),
                    ("POST", "/api/v1/admin/funds-holds/{hold_id}/escalate")}, ours
    no_value = {(m, lg._norm(p)) for (m, p) in lg.NO_VALUE}
    value = {(m, lg._norm(p)) for (m, p) in tuple(lg.STARTING) + tuple(lg.FINISHING) + tuple(lg.IN_HANDLER)}
    assert ours <= no_value and not ours & value


def _held(*holds):
    return fh.Held(tuple((f"fh_{i}", None if a is None else Decimal(a), m) for i, (a, m) in enumerate(holds)))


def test_the_rule():
    whole, part = _held((None, "enforce")), _held(("60", "enforce"), ("15", "shadow"))
    assert whole.whole and whole.blocks(Decimal("1000"))
    assert not part.whole and part.amount == Decimal("75")
    assert not part.blocks(Decimal("75")) and part.blocks(Decimal("74.99")) and part.blocks(None)
    assert fh.decide("enforce", whole, None) == "refuse"
    assert fh.decide("shadow", whole, None) == "would_refuse"
    assert fh.decide("off", whole, None) == "pass"
    assert fh.decide("enforce", None, None) == "pass"
    assert fh.decide("enforce", part, Decimal("80")) == "pass"
    assert fh.decide("enforce", _held((None, "shadow")), None) == "would_refuse", "a hold placed in shadow never refuses"
    assert part.public_id == "fh_0" and _held(("5", "shadow"), (None, "enforce")).public_id == "fh_1"


def test_the_modes():
    assert [fh.resolve_mode(v) for v in (None, "", "off", " Shadow ", "ENFORCE")] == \
        ["off", "off", "off", "shadow", "enforce"]
    assert fh.resolve_mode("enforcing") == "shadow", "an unknown mode is served as shadow"
    assert fh.stored_mode("enforce", "enforce") == "enforce"
    assert {fh.stored_mode(a, b) for a in ("shadow", "enforce") for b in ("shadow", "enforce")} == {"shadow", "enforce"}
    assert fh.stored_mode("enforce", "shadow") == "shadow" and fh.stored_mode("shadow", "enforce") == "shadow"
    assert fh.valid_id("slash-123:abc") and not fh.valid_id("short") and not fh.valid_id("a b c d e f g h")
    assert fh.new_hold_id().startswith("fh_") and len(fh.new_hold_id()) == 27


class _NoDB:
    def execute(self, *a, **k):
        raise AssertionError("off must read nothing")


def test_off_reads_nothing(monkeypatch):
    monkeypatch.setenv(fh.ENV, "off")
    fh.refuse_if_held(_NoDB(), "did:x:a", "/api/v1/token/transfer", debit=Decimal("1"))
    assert fh.held_refusal(_NoDB(), "did:x:a", "/api/v1/token/transfer/bulk") is None
    assert fh.check_drain(_NoDB(), "did:x:a", "/api/v1/admin/treasury/receive", Decimal("1"), "esc-12345678") is None


def test_enforce_fails_closed_and_shadow_counts_when_the_check_cannot_read(monkeypatch):
    monkeypatch.setenv(fh.ENV, "enforce")
    with pytest.raises(TEGException) as e:
        fh.refuse_if_held(_NoDB(), "did:x:a", "/api/v1/token/transfer")
    assert e.value.status_code == 503
    assert "unreadable" in fh.held_refusal(_NoDB(), "did:x:a", "/api/v1/token/transfer/bulk")
    monkeypatch.setenv(fh.ENV, "shadow")
    fh.refuse_if_held(_NoDB(), "did:x:a", "/api/v1/token/transfer")
    assert fh.held_refusal(_NoDB(), "did:x:a", "/api/v1/token/transfer/bulk") is None


def test_the_backstop_is_written_for_shadow_or_enforce_only():
    for m in ("shadow", "enforce"):
        sql = fh.function_sql(m)
        assert f"v_mode     CONSTANT text := '{m}';" in sql and "ERRCODE = 'TF423'" in sql and "__MODE__" not in sql
    with pytest.raises(ValueError):
        fh.function_sql("off")
    assert "BEFORE UPDATE OF token_balance, locked_balance ON agent_teg_profiles" in fh.TRIGGER_SQL


def test_the_refusal_names_the_hold():
    e = fh.refusal("did:x:a", _held((None, "enforce"), ("5", "shadow")), "/api/v1/token/transfer")
    assert e.status_code == 423 and fh.CODE in str(e.detail) and "fh_0" in str(e.detail)
    b = fh.backstop_refusal("did:x:a")
    assert b.status_code == 423 and fh.CODE in str(b.detail)
