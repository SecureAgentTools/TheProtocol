"""V0677 77-S2 (D): the cross-frame audit's FX checks I1 and I2 can fail.

Before this order both always read OK (the seam's discovery, 2026-11-25):
- I1 (the frame's own supply delta is 0) read `delta` from the projection service's supply dict, which no path fills
  with a `delta` key, so it read 0 whatever the ledger said;
- I2 (the FX reserve holds at least its floor) looked for `did:theprotocol:teg_system_fx_reserve`, but the projection
  keeps every system account per emitting TEG as `<id>@<TEG_ID>` (§MONEY-NS, migrations/materialized_balances.sql),
  so it never found the reserve and called the frame "vacuously solvent". A drained reserve (0) has no projected row
  at all, which read the same way.

What these pin, through FastAPI on the real router (only the database and the projection service are fakes):
  1. I1 takes the delta of the store's own supply audit (one statement, the numbers /supply-audit answers): a doctored
     supply (issued 100, circulating 95) fails it, an honest one passes; when the audit cannot be read, I1 says
     "not measured" (ok null), which is neither OK nor a breach;
  2. I2 finds the reserve under its per-TEG id: a doctored reserve below the floor fails it, a negative one fails even
     with no floor, an honest one passes; no reserve row with a floor set reads 0 and fails; no row and no floor is a
     frame without FX (passes, as before);
  3. the two rules themselves (src/services/fx_invariants.py, pure).
I3 (each FxSwapSettled's amount_in x rate = amount_out + fee) was already able to fail and is unchanged.

Run:  python tests/test_cross_frame_fx_checks.py   (or python -m pytest on it)
Needs no database. DATABASE_URL only has to be set for the import (nothing connects).
"""
import importlib
import importlib.util
import os
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
RESERVE = "did:theprotocol:teg_system_fx_reserve"


def _import(name):
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(name)


def _rules():
    spec = importlib.util.spec_from_file_location("fx_invariants", ROOT / "src" / "services" / "fx_invariants.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _R:
    def __init__(self, rows=(), first=None):
        self._rows, self._first = list(rows), first

    def all(self):
        return list(self._rows)

    def fetchall(self):
        return list(self._rows)

    def first(self):
        return self._first

    def scalars(self):
        return self


def _audit(balances, issued="100", circulating="100", floor=None, currency="ECU", supply_readable=True):
    """GET /api/v1/projections/cross-frame-audit over a fake ledger: `balances` are (did, liquid) rows of the projection."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    db_mod = _import("src.database.connection")
    projections = _import("src.routers.projections")

    class _Db:
        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "FROM supply_summary" in sql:
                if not supply_readable:
                    raise RuntimeError("relation supply_summary does not exist")
                return _R(first=SimpleNamespace(issued=Decimal(issued), destroyed=Decimal("0"), fees=Decimal("0"),
                                                transit_net=Decimal("0"), circ=Decimal(circulating), agent_count=1,
                                                neg_accounts=0, neg_sum=Decimal("0")))
            return _R()

    class _Service:
        async def get_all_balances(self):
            # what the real service leaves behind: no `delta` key in it, ever
            self._last_supply_audit = {"tokens_issued": issued, "tokens_destroyed": "0", "tokens_fees_collected": "0",
                                       "transit_net": "0", "net_supply": issued}
            return [SimpleNamespace(agent_did=did, liquid_balance=Decimal(str(v)), staked_balance=Decimal("0"))
                    for did, v in balances]

    saved = {k: os.environ.get(k) for k in ("FRAME_CURRENCY", f"FX_RESERVE_FLOOR_{currency}")}
    os.environ["FRAME_CURRENCY"] = currency
    if floor is None:
        os.environ.pop(f"FX_RESERVE_FLOOR_{currency}", None)
    else:
        os.environ[f"FX_RESERVE_FLOOR_{currency}"] = str(floor)
    try:
        app = FastAPI()
        app.include_router(projections.router)

        async def _get_db():
            yield _Db()

        app.dependency_overrides[db_mod.get_db] = _get_db
        app.dependency_overrides[projections.get_projection_service] = lambda: _Service()
        with TestClient(app) as client:
            r = client.get("/api/v1/projections/cross-frame-audit")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    assert r.status_code == 200, r.text
    return r.json()


def _inv(body, name):
    return body["fx_invariants"][name]


# ── 1. I1 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_i1_passes_an_honest_supply():
    body = _audit([(f"{RESERVE}@eu-teg", 500)])
    i1 = _inv(body, "I1_per_frame_delta_zero")
    assert i1["ok"] is True and i1["delta"] == 0.0, i1
    assert body["status"] == "OK", body["fx_invariants"]


def test_i1_fails_a_doctored_supply():
    body = _audit([(f"{RESERVE}@eu-teg", 500)], issued="100", circulating="95")
    i1 = _inv(body, "I1_per_frame_delta_zero")
    assert i1["ok"] is False and i1["delta"] == 5.0, i1
    assert body["status"] == "BREACH" and body["cross_frame_consistent"] is False


def test_i1_unreadable_is_not_measured_rather_than_ok():
    body = _audit([(f"{RESERVE}@eu-teg", 500)], supply_readable=False)
    i1 = _inv(body, "I1_per_frame_delta_zero")
    assert i1["ok"] is None and i1["delta"] is None, f"a delta nobody read is neither 0 nor OK: {i1}"
    assert "I1_per_frame_delta_zero" in body["fx_invariants"].get("unmeasured", []), body["fx_invariants"]
    assert body["status"] == "OK", "could not verify is not a breach"


# ── 2. I2 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_i2_finds_the_reserve_under_its_per_teg_id_and_passes_an_honest_one():
    body = _audit([(f"{RESERVE}@eu-teg", 500), ("did:theprotocol:someone", 7)], floor=100)
    i2 = _inv(body, "I2_reserve_solvency")
    assert i2["ok"] is True and i2["reserve_balance"] == 500.0 and i2["floor"] == 100.0, i2
    assert i2["reserve_accounts"] == {f"{RESERVE}@eu-teg": 500.0}, i2


def test_i2_fails_a_doctored_reserve_below_the_floor():
    body = _audit([(f"{RESERVE}@eu-teg", 50)], floor=100)
    i2 = _inv(body, "I2_reserve_solvency")
    assert i2["ok"] is False and i2["reserve_balance"] == 50.0, i2
    assert body["status"] == "BREACH"


def test_i2_fails_a_negative_reserve_with_no_floor_set():
    body = _audit([(f"{RESERVE}@eu-teg", -3)])
    i2 = _inv(body, "I2_reserve_solvency")
    assert i2["ok"] is False and i2["floor"] == 0.0, i2


def test_i2_reads_a_missing_reserve_as_zero_when_a_floor_is_set():
    body = _audit([("did:theprotocol:someone", 7)], floor=100)
    i2 = _inv(body, "I2_reserve_solvency")
    assert i2["ok"] is False and i2["reserve_balance"] == 0.0 and i2["reserve_accounts"] == {}, i2


def test_i2_a_frame_without_fx_still_passes():
    body = _audit([("did:theprotocol:someone", 7)])
    i2 = _inv(body, "I2_reserve_solvency")
    assert i2["ok"] is True and i2["reserve_balance"] is None, i2


# ── 3. the pure rules ──────────────────────────────────────────────────────────────────────────────────────────────

def test_the_reserve_account_rule():
    f = _rules()
    assert f.is_reserve_account(RESERVE) and f.is_reserve_account(f"{RESERVE}@asia-teg")
    assert not f.is_reserve_account(f"{RESERVE}x@asia-teg") and not f.is_reserve_account("teg:system:fee_collector@eu")
    assert not f.is_reserve_account(None)


def test_i1_and_i2_verdicts():
    f = _rules()
    eps = Decimal("0.01")
    assert f.i1_verdict(Decimal("0"), eps)["ok"] is True
    assert f.i1_verdict(Decimal("0.02"), eps)["ok"] is False
    assert f.i1_verdict(None, eps) == {"ok": None, "delta": None}
    ok = f.i2_verdict([(f"{RESERVE}@a", Decimal("10")), (f"{RESERVE}@b", Decimal("-1"))], Decimal("0"), "ECU")
    assert ok["ok"] is False and ok["reserve_balance"] == 9.0, "one negative reserve account fails it"
    assert f.i2_verdict([], Decimal("0"), "ECU")["ok"] is True


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # the runner prints every failure and exits non-zero
                failed += 1
                print("FAIL", name, "::", repr(e)[:300])
    sys.exit(1 if failed else 0)
