"""V0677 77-HB3 (DESIGN_2026-11-25_AGENT_REACHABILITY.md, core lines 4 and 5): one reading from the two stamps, the ledger
gets the change and not the pulse, and the list of those changes.

77-HB2 keeps the two facts apart (agents.last_active_at, "it called us"; agents.last_reached_at, "we reached it"), 77-HB4
probes, 77-HB5 puts a reading on the signed card through one contract (`card_states(db, dids)`). This part reads them:
reachable, quiet, not_reachable or unknown, with the time it took that state and never a cause; the ledger hears only
reachable <-> not_reachable, at most once an hour per agent, through the normal emitter, its policy row written first by
migration 0286; the list of changes is durable and readable by the agent's owner and by an admin.

This file pins the rules without a database; tests/test_agent_reachability_v0677_db.py runs them end to end on a real
Postgres (the silent agent's one event, the flapping agent's one an hour, the list, HB5's block, the migration).

RED on v0677/reach-on-card 66d86df0a (77-HB5's tip, this branch's base): services/agent_reachability does not exist, so
this file fails to import; the catalog names no AgentReachabilityChanged and still names AgentHeartbeat, which 77-HB2
stopped emitting; reachability_card loads the reading through importlib and ships cards without it.
"""
from __future__ import annotations

import ast
import importlib
import importlib.abc
import importlib.util
import inspect
import json
import pathlib
import re
import sys
import time
import types
from datetime import datetime, timedelta, timezone

import pytest

from agentvault_registry.services import agent_reachability as AR

UTC = timezone.utc
T0 = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
HOUR = timedelta(hours=1)
VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
DID = "did:theprotocol:eu.test:3c9d2e5f-0000-4000-8000-000000000001"


@pytest.fixture
def th(monkeypatch):
    monkeypatch.delenv("AGENT_NEXT_HEARTBEAT_SECONDS", raising=False)
    return AR.thresholds()


def _st(called=None, reached=None, probe=None, probed=None):
    return AR.Stamps(called=called, reached=reached, probe=probe, probed=probed)


def _stated(state, since=None, changed_at=None, ledger=None, ledger_at=None):
    return AR.Stated(state=state, since=since, changed_at=changed_at or T0 - 2 * HOUR, ledger_state=ledger,
                     ledger_at=ledger_at)


# ---------------------------------------------------------------------------------------------- the thresholds, in one place

def test_the_thresholds_come_from_the_interval_the_registry_asks_and_the_probe_cadence(monkeypatch, th):
    from agentvault_registry.background_tasks import agent_health_checker as H
    from agentvault_registry.services import agent_presence as P
    assert (th.heartbeat_s, th.probe_s) == (P.next_heartbeat_seconds(), H.PROBE_BASE_S) == (300, 300)
    assert th.called_window_s == 2 * 300 + P.STAMP_EVERY_S == 660, "one missed heartbeat, and the minute a stamp may lag"
    assert th.reached_window_s == 2 * 300 + H.CHECK_INTERVAL == 900, "one missed probe, and the cycle a due probe may wait"
    assert th.silent_for_s == 12 * 300 == 3600, "twelve asked intervals: an hour at five minutes"
    assert th.announce_every_s == 3600
    assert th.as_dict() == {"heartbeat_s": 300, "probe_s": 300, "called_window_s": 660, "reached_window_s": 900,
                            "silent_for_s": 3600, "announce_every_s": 3600}
    # the registry slows its clients: the windows follow, read where the interval lives (HB2) ...
    monkeypatch.setenv("AGENT_NEXT_HEARTBEAT_SECONDS", "60")
    small = AR.thresholds()
    assert (small.heartbeat_s, small.called_window_s, small.silent_for_s) == (60, 180, 720)
    # ... and the probe cadence where it lives (HB4)
    monkeypatch.setattr(H, "PROBE_BASE_S", 120)
    assert AR.thresholds().reached_window_s == 2 * 120 + H.CHECK_INTERVAL


# ---------------------------------------------------------------------------------------------- the reading

def test_nothing_to_read_is_unknown(th):
    assert AR.reading(_st(), T0, th) == ("unknown", None)
    assert AR.reading(_st(probe="healthy", probed=T0 - MIN), T0, th) == ("unknown", None), "a word with no stamp is no sign of life"


def test_a_sign_of_life_inside_its_window_is_reachable(th):
    assert AR.reading(_st(called=T0 - 10 * MIN), T0, th) == ("reachable", None)
    assert AR.reading(_st(reached=T0 - 14 * MIN), T0, th) == ("reachable", None)
    assert AR.reading(_st(called=T0 - 30 * MIN, reached=T0 - 2 * MIN), T0, th)[0] == "reachable", "either stamp is life"
    # a probe that failed while the window still runs changes nothing: one probe is not a verdict
    assert AR.reading(_st(reached=T0 - 10 * MIN, probe="unreachable", probed=T0 - MIN), T0, th)[0] == "reachable"


def test_past_its_window_it_is_quiet_from_the_moment_the_window_ran_out(th):
    assert AR.reading(_st(called=T0 - 20 * MIN), T0, th) == ("quiet", T0 - 20 * MIN + 11 * MIN)
    assert AR.reading(_st(reached=T0 - 40 * MIN), T0, th) == ("quiet", T0 - 40 * MIN + 15 * MIN)
    # the later of the two windows decides
    assert AR.reading(_st(called=T0 - 13 * MIN, reached=T0 - 16 * MIN), T0, th) == ("quiet", T0 - MIN)
    # a probe that failed BEFORE its last sign of life says nothing about now
    assert AR.reading(_st(called=T0 - 20 * MIN, probe="unhealthy", probed=T0 - 30 * MIN), T0, th)[0] == "quiet"


def test_silent_for_twelve_intervals_it_is_not_reachable_from_the_end_of_the_wait(th):
    assert AR.reading(_st(called=T0 - 59 * MIN), T0, th)[0] == "quiet"
    assert AR.reading(_st(called=T0 - 61 * MIN), T0, th) == ("not_reachable", T0 - 61 * MIN + HOUR)


def test_a_probe_that_failed_after_its_last_sign_of_life_is_not_reachable_once_the_window_ran_out(th):
    # reached 16 min ago (its window ran out a minute ago), a probe failed 5 min ago: not reachable since the window ran out
    assert AR.reading(_st(reached=T0 - 16 * MIN, probe="unhealthy", probed=T0 - 5 * MIN), T0, th) == (
        "not_reachable", T0 - MIN)
    # quiet for a while, then a probe fails: not reachable since that probe
    assert AR.reading(_st(called=T0 - 30 * MIN, probe="unreachable", probed=T0 - 3 * MIN), T0, th) == (
        "not_reachable", T0 - 3 * MIN)
    # never a sign of life, and a probe that failed: not reachable since that probe
    assert AR.reading(_st(probe="unreachable", probed=T0 - 7 * MIN), T0, th) == ("not_reachable", T0 - 7 * MIN)


def test_the_reading_is_four_words_and_a_time_whatever_the_probe_said(th):
    for probe in ("healthy", "unhealthy", "unreachable", None):
        for called in (None, T0 - MIN, T0 - 30 * MIN, T0 - 3 * HOUR):
            state, since = AR.reading(_st(called=called, probe=probe, probed=T0 - 2 * MIN if probe else None), T0, th)
            assert state in AR.READING_STATES and (since is None or isinstance(since, datetime))
    assert AR.READING_STATES == ("reachable", "quiet", "not_reachable", "unknown")
    from agentvault_registry.services import reachability_card as RC
    assert RC.READING_STATES == AR.READING_STATES, "the card states exactly the words the reading has"


# ---------------------------------------------------------------------------------------------- the decision

def test_a_first_reading_is_recorded_and_never_announced(th):
    d = AR.decide(_st(called=T0 - MIN), None, T0, th)
    assert (d.first, d.state, d.since, d.change) == (True, "reachable", None, None), \
        "a first reading cannot say when it took the state: the stamps keep only the latest sign of life"
    assert (d.ledger, d.ledger_to) == ("baseline", "reachable"), "the ledger's first word, set without an event"
    d = AR.decide(_st(called=T0 - 3 * HOUR), None, T0, th)
    assert (d.state, d.ledger) == ("not_reachable", "baseline") and d.since == T0 - 3 * HOUR + HOUR
    d = AR.decide(_st(), None, T0, th)
    assert (d.first, d.state, d.ledger) == (True, "unknown", None)
    d = AR.decide(_st(called=T0 - 20 * MIN), None, T0, th)
    assert (d.state, d.ledger) == ("quiet", None)


def test_reachable_to_quiet_and_back_is_a_change_and_never_an_announcement(th):
    d = AR.decide(_st(called=T0 - 20 * MIN), _stated("reachable", ledger="reachable"), T0, th)
    assert d.change == ("reachable", "quiet", T0 - 9 * MIN) and d.ledger is None
    quiet = _stated("quiet", since=T0 - 9 * MIN, ledger="reachable")
    d = AR.decide(_st(called=T0 - MIN), quiet, T0, th)
    assert d.change == ("quiet", "reachable", T0 - MIN) and d.ledger is None, "it came back: the ledger already says reachable"


def test_quiet_to_not_reachable_is_announced_from_the_ledgers_last_word(th):
    quiet = _stated("quiet", since=T0 - 50 * MIN, ledger="reachable")
    d = AR.decide(_st(called=T0 - 61 * MIN), quiet, T0, th)
    assert d.change == ("quiet", "not_reachable", T0 - MIN)
    assert (d.ledger, d.ledger_from, d.ledger_to) == ("announce", "reachable", "not_reachable")


def test_at_most_one_announcement_an_hour_while_the_card_follows_the_reading(th):
    # announced not reachable 30 minutes ago; it calls again: the stated reading changes, the ledger waits
    down = _stated("not_reachable", since=T0 - 40 * MIN, ledger="not_reachable", ledger_at=T0 - 30 * MIN)
    d = AR.decide(_st(called=T0 - MIN), down, T0, th)
    assert d.change == ("not_reachable", "reachable", T0 - MIN) and d.ledger is None
    # the hour passed and it stayed changed: announced now, with no new change
    up = _stated("reachable", since=T0 - 50 * MIN, ledger="not_reachable", ledger_at=T0 - 61 * MIN)
    d = AR.decide(_st(called=T0 - MIN), up, T0, th)
    assert d.change is None and (d.ledger, d.ledger_from, d.ledger_to) == ("announce", "not_reachable", "reachable")
    # exactly at the hour it may speak again
    edge = _stated("reachable", since=T0 - 50 * MIN, ledger="not_reachable", ledger_at=T0 - HOUR)
    assert AR.decide(_st(called=T0 - MIN), edge, T0, th).ledger == "announce"


def test_a_flap_that_returned_inside_the_hour_is_never_announced(th):
    # the ledger heard reachable; the agent went down and came back before the hour allowed a word: nothing to say
    back = _stated("reachable", since=T0 - 5 * MIN, ledger="reachable", ledger_at=T0 - 61 * MIN)
    d = AR.decide(_st(called=T0 - MIN), back, T0, th)
    assert d.change is None and d.ledger is None


def test_quiet_and_unknown_are_never_the_ledgers_word(th):
    for live, stated in ((_st(called=T0 - 20 * MIN), _stated("reachable", ledger="not_reachable", ledger_at=T0 - 5 * HOUR)),
                         (_st(called=T0 - 20 * MIN), _stated("quiet", since=T0 - 9 * MIN, ledger="not_reachable"))):
        d = AR.decide(live, stated, T0, th)
        assert d.state == "quiet" and d.ledger is None, "quiet is the wait, never a verdict"
    assert AR.LEDGER_STATES == ("reachable", "not_reachable")


def test_a_known_word_after_unknown_is_the_ledgers_baseline_not_an_event(th):
    d = AR.decide(_st(called=T0 - MIN), _stated("unknown"), T0, th)
    assert d.change[:2] == ("unknown", "reachable") and (d.ledger, d.ledger_to) == ("baseline", "reachable")


def test_reachable_since_is_the_first_sign_of_life_after_the_previous_reading_began(th):
    down = _stated("not_reachable", since=T0 - 20 * MIN, ledger="not_reachable", ledger_at=T0 - 5 * HOUR)
    # it called 4 min ago and we reached it 2 min ago: reachable since the call, the earlier of the two
    d = AR.decide(_st(called=T0 - 4 * MIN, reached=T0 - 2 * MIN), down, T0, th)
    assert d.change == ("not_reachable", "reachable", T0 - 4 * MIN) and d.ledger == "announce"
    # an old reach before the reading turned does not count
    d = AR.decide(_st(called=T0 - 3 * MIN, reached=T0 - 25 * MIN), down, T0, th)
    assert d.change[2] == T0 - 3 * MIN


# ---------------------------------------------------------------------------------------------- the event

def test_the_event_carries_the_change_and_no_cause():
    data = AR.event_data(DID, "reachable", "not_reachable", T0)
    assert data == {"agent_did": DID, "from_state": "reachable", "to_state": "not_reachable", "since": T0.isoformat()}
    assert AR.CHANGE_EVENT_TYPE == "AgentReachabilityChanged"
    with pytest.raises(ValueError):
        AR.event_data(DID, "reachable", "quiet", T0)          # quiet never goes to the ledger
    with pytest.raises(ValueError):
        AR.event_data(DID, None, "reachable", T0)             # the ledger's first word is never an event


def test_the_emit_names_its_type_where_the_catalog_scan_reads_it():
    """The catalog test (test_emission_policy_catalog) reads the literal at the emit call; a constant there is
    unresolved and the scan refuses it."""
    tree = ast.parse(inspect.getsource(AR))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "id", getattr(n.func, "attr", None)) == "emit_or_report"]
    assert len(calls) == 1, "one emit point"
    kw = {k.arg: k.value for k in calls[0].keywords}
    assert isinstance(kw["event_type"], ast.Constant) and kw["event_type"].value == AR.CHANGE_EVENT_TYPE
    assert isinstance(kw["idempotency_key"], ast.expr) and not isinstance(kw["idempotency_key"], ast.Constant)


def test_the_event_key_names_the_agent_and_the_change_and_is_never_reused():
    """The key is stored on the change and sent again under it; its random part keeps a change numbered again (a
    restore of the registry's database, 0286 downgraded and applied again) from reusing a key the store already holds,
    which the store would take as done and the ledger would never hear. RED on 33c551f3b: the key was the number."""
    k1, k2 = AR.event_key(DID, 42), AR.event_key(DID, 42)
    assert k1.startswith(f"agent_reachability:{DID}:42:") and len(k1) <= 128
    assert k1 != k2, "the same agent and number twice: two keys"
    assert AR.event_key(DID, 42, "n0nce") == f"agent_reachability:{DID}:42:n0nce"
    assert not AR.event_key(DID, 43).startswith(f"agent_reachability:{DID}:42:")


class _Resp:
    status = 201

    async def json(self):
        return {"id": "evt-1"}

    async def text(self):
        return ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _HttpSession:
    def __init__(self):
        self.posts, self.closed = [], False

    def post(self, url, data=None, headers=None):
        self.posts.append(json.loads(data))
        return _Resp()


async def _noop(*a, **k):
    return None


def _real_emitter(monkeypatch):
    from agentvault_registry import event_emitter as ee
    em = ee.EventEmitter(event_store_url="http://store.invalid", internal_api_key="k", source_service="registry")
    em.session = _HttpSession()
    monkeypatch.setattr(em, "_ensure_session", _noop)
    monkeypatch.setattr(em, "_refresh_ssl_if_needed", _noop)
    monkeypatch.setattr(em, "_broadcast_to_ws", _noop)
    monkeypatch.setattr(ee, "_emission_policy_cache_ts", time.monotonic())   # fresh: the test's rows are the table
    return ee, em


def _row(n=7):
    return types.SimpleNamespace(id=n, agent_did=DID, event_from="reachable", to_state="not_reachable", since=T0,
                                 event_key=AR.event_key(DID, n))


async def test_the_emitter_consults_the_policy_row_before_it_writes(monkeypatch):
    ee, em = _real_emitter(monkeypatch)
    row = {"emit_from_teg": False, "emit_from_registry": False, "skip_in_projection": True}
    monkeypatch.setattr(ee, "_emission_policy_cache", {"AgentReachabilityChanged": dict(row)})
    assert await AR.emit_change(em, _row()) is True and em.session.posts == [], "the row says no: nothing is written"
    monkeypatch.setattr(ee, "_emission_policy_cache", {"AgentReachabilityChanged": {**row, "emit_from_registry": True}})
    row7 = _row()
    assert await AR.emit_change(em, row7) is True
    assert [(p["event_type"], p["aggregate_id"], p["idempotency_key"], p["source_service"]) for p in em.session.posts] == [
        ("AgentReachabilityChanged", DID, row7.event_key, "registry")]
    assert em.session.posts[0]["data"] == AR.event_data(DID, "reachable", "not_reachable", T0)
    # enforce with no row for the type: refused, so the row must exist before the first emit (migration 0286)
    monkeypatch.setenv("EVENT_EMITTER_POLICY_MODE", "enforce")
    monkeypatch.setattr(ee, "_emission_policy_cache", {"AgentCreated": dict(row)})
    await AR.emit_change(em, _row(8))
    assert len(em.session.posts) == 1


# ---------------------------------------------------------------------------------------------- migration 0286, the row first

def _mig():
    files = sorted(VERSIONS.glob("0286_*.py"))
    assert len(files) == 1, f"one migration numbered 0286: {[f.name for f in files]}"
    spec = importlib.util.spec_from_file_location(files[0].stem, files[0])
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return files[0], m


def test_migration_0286_seeds_the_events_row_before_anything_else_and_chains_on_this_tree():
    path, m = _mig()
    assert m.revision == "0286_agent_reachability" and len(m.revision) <= 32
    # its parent is a revision of this tree (re-chained at each cut, so the test names no literal parent)
    assert m.down_revision and (VERSIONS / f"{m.down_revision}.py").is_file(), m.down_revision
    assert m.EMISSION_POLICY_ROWS == {"AgentReachabilityChanged": (True, False, True)}, \
        "registry yes, TEG never, skipped in projections: it moves no balance"
    src = inspect.getsource(m.upgrade)
    i_row, i_table = src.find("event_emission_policies"), src.find("CREATE TABLE")
    assert -1 not in (i_row, i_table) and i_row < i_table, "the row is written first"
    from agentvault_registry import event_emitter as ee
    assert "AgentReachabilityChanged" not in ee.BALANCE_MOVING_EVENT_TYPES


def test_migration_0286_writes_the_row_from_its_one_literal(monkeypatch):
    """The flags the INSERT writes are EMISSION_POLICY_ROWS' (the literal the catalog test reads), never a second copy
    in the SQL: change the literal and the row follows. RED on 33c551f3b: the INSERT spelled its own flags."""
    path, m = _mig()
    seen = []

    class _Bind:
        def execute(self, stmt, params=None):
            seen.append((str(stmt), params))

    monkeypatch.setattr(m, "op", types.SimpleNamespace(get_bind=lambda: _Bind()))
    monkeypatch.setitem(m.EMISSION_POLICY_ROWS, "AgentReachabilityChanged", (False, True, False))
    m.upgrade()
    rows = [params for sql, params in seen if "event_emission_policies" in sql]
    assert rows == [{"evt": "AgentReachabilityChanged", "reg": False, "teg": True, "skip": False}], rows
    assert "event_emission_policies" in seen[0][0], "and it is still the first thing written"


_SQL_WRITE = re.compile(r"\b(INSERT INTO|(?<!FOR )UPDATE|DELETE FROM|DROP TABLE(?: IF EXISTS)?|TRUNCATE(?: TABLE)?|ALTER TABLE|"
                        r"CREATE TABLE(?: IF NOT EXISTS)?)\s+(\w+)")


def _writes(source: str):
    """(verb, table) for every SQL write in the source's string literals (f-strings and adjacent literals included). A
    `FOR UPDATE` clause is a row lock, not a write (the emit pass's claim reads FOR UPDATE SKIP LOCKED)."""
    out = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out |= {(" ".join(v.split()), t) for v, t in _SQL_WRITE.findall(node.value)}
    return out


def test_nothing_here_edits_the_ledger_or_backfills_history():
    """The AgentHeartbeat rows stay where they are: the reading writes only its own two tables, and migration 0286 only
    its policy row and its two tables, which start empty (no INSERT ... SELECT: the first reading is the worker's, and it
    announces nothing)."""
    assert _writes(inspect.getsource(AR)) == {("INSERT INTO", "agent_reachability"), ("UPDATE", "agent_reachability"),
                                              ("INSERT INTO", "agent_reachability_changes"),
                                              ("UPDATE", "agent_reachability_changes")}
    path, m = _mig()
    assert _writes(path.read_text(encoding="utf-8")) == {
        ("INSERT INTO", "event_emission_policies"), ("DELETE FROM", "event_emission_policies"),
        ("CREATE TABLE IF NOT EXISTS", "agent_reachability"), ("CREATE TABLE IF NOT EXISTS", "agent_reachability_changes"),
        ("DROP TABLE IF EXISTS", "agent_reachability"), ("DROP TABLE IF EXISTS", "agent_reachability_changes")}
    assert {t for v, t in _writes(inspect.getsource(m.upgrade)) if v == "INSERT INTO"} == {"event_emission_policies"}


def test_the_catalog_names_the_change_and_no_longer_the_heartbeat():
    from agentvault_registry.core.event_catalog import REGISTRY_EMITS, TEG_EMITS
    assert "AgentReachabilityChanged" in REGISTRY_EMITS and "AgentReachabilityChanged" not in TEG_EMITS
    assert "AgentHeartbeat" not in REGISTRY_EMITS, "77-HB2 stopped emitting it; its policy row stays as history"


# ---------------------------------------------------------------------------------------------- HB5's card reads it directly

def test_the_card_reads_the_reading_directly():
    from agentvault_registry.services import reachability_card as RC
    assert RC._reading_card_states is AR.card_states
    src = inspect.getsource(RC)
    for gone in ("importlib", "_MISSING_SAID", "is not in this build"):
        assert gone not in src, gone


class _Absent(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == AR.__name__:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None


def test_a_build_without_the_reading_fails_to_import_the_cards_home_extensions(monkeypatch):
    import agentvault_registry.services as pkg
    for mod in ("agent_reachability", "reachability_card", "home_extensions"):
        monkeypatch.delitem(sys.modules, f"{pkg.__name__}.{mod}", raising=False)
        monkeypatch.delattr(pkg, mod, raising=False)
    monkeypatch.setattr(sys, "meta_path", [_Absent()] + sys.meta_path)
    with pytest.raises(ModuleNotFoundError) as e:
        importlib.import_module(f"{pkg.__name__}.home_extensions")
    assert e.value.name == AR.__name__


def test_the_card_routers_import_the_home_extensions_at_boot():
    """So the boot-import gate (import agentvault_registry.main) is where a build without the reading stops."""
    src_root = pathlib.Path(AR.__file__).resolve().parents[1]
    for rel in ("routers/agent_cards.py", "routers/quantum_agent_cards.py"):
        tree = ast.parse((src_root / rel).read_text(encoding="utf-8"))
        top = [n for n in tree.body if isinstance(n, ast.ImportFrom) and (n.module or "").endswith("services.home_extensions")]
        assert top, f"{rel} imports services.home_extensions at module level"
    main = (src_root / "main.py").read_text(encoding="utf-8")
    assert "agent_cards" in main and "quantum_agent_cards" in main


# ---------------------------------------------------------------------------------------------- the probing cycle reads them

async def test_the_probing_cycle_reads_the_agents_after_its_probes_and_a_failure_there_never_stops_it(monkeypatch):
    from agentvault_registry.background_tasks import agent_health_checker as H
    order = []

    async def probes():
        order.append("probes")
        return (3, 1, 2, 1, 0, 0, 0)

    async def readings(**kw):
        order.append("readings")
        return {"evaluated": 9, "changed": 1}
    monkeypatch.setattr(H, "_check_all_agents", probes)
    monkeypatch.setattr(AR, "evaluate_cycle", readings)
    w = H.AgentHealthChecker()
    await w._cycle_once()
    assert order == ["probes", "readings"]
    assert w._stats["reading"] == {"evaluated": 9, "changed": 1} and w._stats["reading_error"] is None

    async def broken(**kw):
        raise RuntimeError("the reading's table is locked")
    monkeypatch.setattr(AR, "evaluate_cycle", broken)
    await w._cycle_once()
    assert w._stats["checked"] == 3 and "RuntimeError" in w._stats["reading_error"]


# ---------------------------------------------------------------------------------------------- the list, readable

def test_the_owner_and_the_admin_read_the_list_and_only_an_admin_reads_every_agent():
    from agentvault_registry.main import app
    from agentvault_registry.services import admin_route_rule as R
    by = {(m, p): f for m, p, f in R.admin_route_rule(app)["routes"]}
    assert by[("GET", "/api/v1/admin/agent-health/reachability")] == ["platform"]
    paths = {(m, r.path) for r in R.served_routes(app) for m in getattr(r, "methods", ()) or ()}   # the effective routes
    assert ("GET", "/api/v1/developers/me/agents/{agent_did}/reachability") in paths
    assert ("GET", "/api/v1/developers/me/agents/{agent_did}/reachability") not in by, "a member's route, its owner check inside"
