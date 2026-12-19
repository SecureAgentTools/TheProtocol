"""86-AB: a failed full-history breakdown backs off instead of running again at every check.

WHY THIS EXISTS. The auditor's transit-by-kind breakdown reads the whole history (3.6 s on EU, 15 s
on sbx-alpha, 56-126 s on the retired frames of 23-28 million events, a 240 s limit). A refresh that
failed left the cache stale, so the next check, about 75 s later, ran the whole query again, and so on
for as long as it failed. 86-AB makes the Nth failure in a row cost 2^N check intervals of waiting
(two, four, eight ... up to a cap of 30 minutes); a success clears it.

The contract these tests pin, each against the real `_supply_composition` and `_do_audit` with a
fake database pool and a clock the test moves:
  - after a failed refresh the very next check does NOT run the breakdown again (the control: it does
    after the wait);
  - the wait doubles to the cap and holds there;
  - a success clears it, and the next failure starts again from the first wait;
  - one frame's failures never delay another frame;
  - the stale figures keep showing, with the age they have, and the published composition has the same
    keys as before (nothing new in a published figure);
  - the verdict (delta, status, atomic status) is the same whether the breakdown fails, is skipped
    or succeeds;
  - the state is visible: a series per frame in /metrics (from memory only, no series for a frame
    never refreshed) and one log line per failure and one when it clears.

Each test carries its own control, so none passes by the call simply never happening. AUDITOR_TREE
points the suite at another checkout (the base run).
"""
import asyncio
import importlib
import logging
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = os.getenv("AUDITOR_TREE") or HERE

CHECK = 75.0   # about one check, in seconds (the 60 s interval plus the cycle's own work)


def _purge():
    for name in [n for n in sys.modules if n == "src" or n.startswith("src.")]:
        del sys.modules[name]


@pytest.fixture()
def main(tmp_path, monkeypatch):
    _purge()
    for k in list(os.environ):
        if k.endswith("_EVENT_STORE_URL") or k.endswith("_ES_DSN") or (k.startswith("AUDITOR_") and k != "AUDITOR_TREE"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FRONTEND_DIR", os.path.join(TREE, "frontend"))
    monkeypatch.setenv("STATS_CACHE_MIN_INTERVAL_SEC", "300")
    monkeypatch.syspath_prepend(TREE)
    module = importlib.import_module("src.auditor.main")
    module._stats_cache.clear()
    module._stats_cache_at.clear()
    module._transit_cache.clear()
    if hasattr(module, "_transit_backoff"):
        module._transit_backoff.clear()
    yield module
    _purge()


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


KINDS = [{"kind": "transfer_settlement", "events": 10, "net_to_balances": 5.0}]


class Store:
    """What the fake database does with the breakdown query: counts its runs, fails on demand."""

    def __init__(self, rows=None):
        self.runs = 0
        self.fail = False
        self.rows = rows if rows is not None else KINDS


class _Txn:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Con:
    def __init__(self, main, store):
        self.main, self.store = main, store

    async def fetchrow(self, sql, *a):
        if "supply_summary" in sql:
            return {"i": 1000.0, "d": 0.0, "t": 5.0}
        return {"treasury": 1.0, "fee_collector": 0.0, "fx_reserve": 0.0, "fx_router": 0.0, "escrow": 0.0,
                "agents": 995.0, "total_staked": 0.0, "holder_count": 3}

    async def fetch(self, sql, *a, **kw):
        if sql == self.main.TRANSIT_KIND_SQL:
            self.store.runs += 1
            if self.store.fail:
                raise TimeoutError()      # asyncpg's timeout classes stringify empty, as the auditor's comment says
            return list(self.store.rows)
        return []

    async def execute(self, *a, **kw):
        return None

    def transaction(self):
        return _Txn()


class _Pool:
    def __init__(self, main, store):
        self.main, self.store = main, store

    def acquire(self):
        main, store = self.main, self.store

        class _Ctx:
            async def __aenter__(self_inner):
                return _Con(main, store)

            async def __aexit__(self_inner, *a):
                return False

        return _Ctx()


@pytest.fixture()
def world(main, monkeypatch):
    """A clock the test moves, a store per frame, and an in-memory meta (the baseline the composition keeps)."""
    clock = Clock()
    monkeypatch.setattr(main, "_transit_clock", clock, raising=False)
    monkeypatch.setattr(main, "AUDIT_INTERVAL", 60)
    monkeypatch.setattr(main, "_TRANSIT_BACKOFF_CAP_SEC", 1800.0, raising=False)
    monkeypatch.setattr(main, "_TRANSIT_REFRESH_SEC", 1800.0)
    stores = {}
    meta = {}

    async def get_pool(frame):
        return _Pool(main, stores.setdefault(frame["id"], Store()))

    async def get_meta(key):
        return meta.get(key)

    async def set_meta(key, value):
        meta[key] = value

    monkeypatch.setattr(main, "_get_pool", get_pool)
    monkeypatch.setattr(main.db, "get_meta", get_meta)
    monkeypatch.setattr(main.db, "set_meta", set_meta)

    class W:
        pass

    w = W()
    w.main, w.clock, w.stores = main, clock, stores

    def store(fid="f1"):
        return stores.setdefault(fid, Store())

    def check(fid="f1"):
        """One check of one frame: the composition read (the only place the breakdown is refreshed)."""
        return asyncio.run(main._supply_composition({"id": fid, "currency": "ECU"}))

    w.store, w.check = store, check
    return w


def _metric(main, name, fid="f1"):
    text = asyncio.run(main.metrics()).body.decode()
    for line in text.splitlines():
        if line.startswith(f'{name}{{frame="{fid}"}} '):
            return float(line.split()[-1])
    return None


def test_red_a_failed_refresh_is_not_run_again_at_the_next_check(world):
    world.store().fail = True

    world.check()
    assert world.store().runs == 1

    world.clock.advance(CHECK)                 # the next check
    world.check()
    assert world.store().runs == 1, "the failed breakdown ran again at the very next check"

    # THE CONTROL: the query is reachable and is run again once the wait is over, so the silence above
    # is the back-off and not a dead probe.
    world.clock.advance(200.0)
    world.check()
    assert world.store().runs == 2


def test_red_the_wait_doubles_to_the_cap_and_holds_there(world):
    world.store().fail = True
    waits = []
    for _ in range(8):
        runs = world.store().runs
        world.check()
        assert world.store().runs == runs + 1, "an attempt that was due was not made"
        wait = _metric(world.main, "auditor_transit_refresh_backoff_seconds")
        waits.append(wait)
        # one second short of the wait: not tried; the wait over: tried
        world.clock.advance(wait - 1.0)
        world.check()
        assert world.store().runs == runs + 1, f"tried again after {wait - 1.0:.0f}s of a {wait:.0f}s wait"
        world.clock.advance(1.0)
    assert waits == [120.0, 240.0, 480.0, 960.0, 1800.0, 1800.0, 1800.0, 1800.0]


def test_red_a_success_clears_it_and_the_next_failure_starts_again(world):
    s = world.store()
    s.fail = True
    world.check()
    world.clock.advance(121.0)
    world.check()                               # the second failure: wait 240 s
    assert _metric(world.main, "auditor_transit_refresh_backoff_seconds") == 240.0
    assert _metric(world.main, "auditor_transit_refresh_failures") == 2.0

    s.fail = False
    world.clock.advance(241.0)
    comp = world.check()                        # the success
    assert comp["transit_by_kind"][0]["kind"] == "transfer_settlement"
    assert _metric(world.main, "auditor_transit_refresh_failures") == 0.0
    assert _metric(world.main, "auditor_transit_refresh_backoff_seconds") == 0.0
    assert _metric(world.main, "auditor_transit_refresh_retry_in_seconds") == 0.0

    # the breakdown goes stale again (a refresh is due) and fails once: the FIRST wait, not a third
    world.main._transit_cache["f1"]["at"] = "2000-01-01T00:00:00+00:00"
    s.fail = True
    runs = s.runs
    world.check()
    assert s.runs == runs + 1
    assert _metric(world.main, "auditor_transit_refresh_backoff_seconds") == 120.0
    world.clock.advance(CHECK)
    world.check()
    assert s.runs == runs + 1, "the wait after a cleared back-off was not the first one"


def test_red_one_frames_failures_never_delay_another(world):
    world.store("bad").fail = True
    world.check("bad")
    world.clock.advance(CHECK)
    world.check("bad")
    assert world.store("bad").runs == 1

    # THE CONTROL: the other frame is refreshed on its own schedule, in the same breath
    world.check("good")
    assert world.store("good").runs == 1
    assert _metric(world.main, "auditor_transit_refresh_failures", "good") == 0.0
    assert _metric(world.main, "auditor_transit_refresh_failures", "bad") == 1.0


def test_red_the_stale_figures_keep_showing_with_their_age_and_nothing_new_is_published(world):
    s = world.store()
    first = world.check()                       # a success: the figures and the time they were read
    assert first["transit_by_kind_at"] is not None
    stale_at = first["transit_by_kind_at"]
    world.main._transit_cache["f1"]["at"] = stale_at = "2000-01-01T00:00:00+00:00"   # long past its refresh time

    s.fail = True
    failed = world.check()                      # the refresh fails: the old figures are served
    world.clock.advance(CHECK)
    skipped = world.check()                     # the wait: the same figures, the same age
    assert s.runs == 2                          # the success and the one failure, nothing during the wait

    for comp in (failed, skipped):
        assert comp["transit_by_kind_at"] == stale_at, "the stale figures lost their age"
        assert [r["kind"] for r in comp["transit_by_kind"]] == ["transfer_settlement"]
    assert failed == skipped, "the published figures differ between the failing check and the waiting one"
    # no key is added to a published figure; the back-off shows in /metrics and the log only
    assert set(failed) == {
        "issued", "destroyed", "transit_net", "circulating", "issued_minus_circulating", "transit_baseline",
        "transit_baseline_at", "transit_drift", "transit_drift_status", "currency", "buckets", "holder_count",
        "top_holders", "reconciled", "transit_by_kind", "transit_by_kind_at",
    }


def test_red_a_first_ever_failure_backs_off_too(world):
    world.store().fail = True
    first = world.check()                       # no cache at all: the catch-all remainder, as today
    assert first["transit_by_kind_at"] is None
    assert [r["kind"] for r in first["transit_by_kind"]] == ["transfer_settlement"]
    world.clock.advance(CHECK)
    again = world.check()
    assert world.store().runs == 1
    assert again == first


def _result_rows(main, monkeypatch, world):
    """_do_audit's collaborators, with the verdict's sources fixed: whatever happens to the breakdown, the
    live read says OK with delta 0 and the atomic read agrees."""
    recorded = []

    async def read_supply_audit(*a, **kw):
        return {"tokens_issued": 1000.0, "total_circulating": 1000.0, "delta": 0.0, "status": "OK"}

    async def atomic(frame):
        return {"tokens_issued": 1000.0, "total_circulating": 1000.0, "tokens_destroyed": 0.0, "atomic_delta": 0.0,
                "atomic_status": "OK", "agent_count": 3, "net_supply": 1000.0, "tokens_fees_collected": 0.0}

    async def none(*a, **kw):
        return None

    async def record_audit(**kw):
        recorded.append(kw)
        return {"frame": kw["frame"], "delta": kw["delta"], "status": kw["status"],
                "atomic_delta": kw["atomic_delta"], "atomic_status": kw["atomic_status"],
                "extra_data": kw["extra_data"]}

    monkeypatch.setattr(main.tls_client, "read_supply_audit", read_supply_audit)
    monkeypatch.setattr(main, "_atomic_invariant", atomic)
    for name in ("_true_supply", "_solvency", "_per_user_integrity", "_staked_cross_check", "_share_registry",
                 "_escrow_invariant", "_native_supply", "_emit_attestation", "broadcast"):
        monkeypatch.setattr(main, name, none)
    monkeypatch.setattr(main.db, "record_audit", record_audit)
    return recorded


def test_red_the_verdict_is_the_same_failing_waiting_or_succeeding(world, monkeypatch):
    main = world.main
    recorded = _result_rows(main, monkeypatch, world)
    frame = {"id": "f1", "url": "http://store.invalid", "currency": "ECU"}

    def cycle():
        return asyncio.run(main._do_audit(frame))

    world.store().fail = True
    failing = cycle()
    world.clock.advance(CHECK)
    waiting = cycle()
    assert world.store().runs == 1, "the waiting cycle ran the breakdown"
    world.store().fail = False
    world.clock.advance(400.0)
    succeeding = cycle()
    assert world.store().runs == 2, "the cycle after the wait did not refresh"

    keys = ("delta", "status", "atomic_delta", "atomic_status")
    verdicts = [{k: r[k] for k in keys} for r in (failing, waiting, succeeding)]
    assert verdicts[0] == verdicts[1] == verdicts[2] == {
        "delta": 0.0, "status": "OK", "atomic_delta": 0.0, "atomic_status": "OK"}
    # the three cycles really were three, recorded with the same verdict columns
    assert len(recorded) == 3
    assert {(r["delta"], r["status"], r["atomic_delta"], r["atomic_status"]) for r in recorded} == {(0.0, "OK", 0.0, "OK")}


def test_red_the_state_is_visible_in_metrics_without_a_database_and_in_one_log_line_per_change(world, monkeypatch, caplog):
    main = world.main
    # nothing refreshed yet: no series, and no zero standing in for a reading that was not made
    text = asyncio.run(main.metrics()).body.decode()
    assert "auditor_transit_refresh" not in text

    async def forbidden(*a, **kw):
        raise AssertionError("/metrics touched the database")

    monkeypatch.setattr(main.db, "get_stats", forbidden)
    caplog.set_level(logging.INFO)
    s = world.store()
    s.fail = True
    world.check()
    world.clock.advance(CHECK)
    world.check()                               # waiting: no new line, no new run
    world.clock.advance(100.0)
    world.check()                               # the wait is over: the second failure

    assert _metric(main, "auditor_transit_refresh_failures") == 2.0
    assert _metric(main, "auditor_transit_refresh_backoff_seconds") == 240.0
    assert _metric(main, "auditor_transit_refresh_retry_in_seconds") == 240.0
    world.clock.advance(100.0)
    assert _metric(main, "auditor_transit_refresh_retry_in_seconds") == 140.0   # it counts down at the scrape

    lines = [r.getMessage() for r in caplog.records if "back-off" in r.getMessage()]
    assert len(lines) == 2, lines               # one per failure; none for the waiting check
    assert "next attempt in 120s" in lines[0] and "next attempt in 240s" in lines[1]

    s.fail = False
    world.clock.advance(200.0)
    world.check()
    cleared = [r.getMessage() for r in caplog.records if "back-off cleared" in r.getMessage()]
    assert len(cleared) == 1 and "2 failed refresh" in cleared[0]
    assert _metric(main, "auditor_transit_refresh_failures") == 0.0


def test_the_backoff_state_is_read_by_nothing_that_decides_a_verdict():
    """The names of the back-off are used in the refresh step, the helpers and /metrics, and nowhere else."""
    src = open(os.path.join(TREE, "src", "auditor", "main.py"), encoding="utf-8").read()
    if "_transit_backoff" not in src:
        pytest.fail("the back-off is not in the auditor (red on the base)")
    import re
    allowed = {"_supply_composition", "_transit_backoff_wait", "_transit_backoff_active", "_transit_backoff_failed",
               "_transit_backoff_ok", "_transit_backoff_metrics_lines", "metrics"}
    owners = set()
    current = None
    for line in src.splitlines():
        m = re.match(r"^(?:async )?def (\w+)\(", line)
        if m:
            current = m.group(1)
        elif line and not line[0].isspace():
            current = None      # a module-level line: it belongs to no function
        if "_transit_backoff" in line or "_transit_clock" in line:
            owners.add(current)
    owners.discard(None)    # the module-level definitions before any function
    assert owners <= allowed, f"the back-off is read in {sorted(owners - allowed)}"
    assert "_do_audit" not in owners
