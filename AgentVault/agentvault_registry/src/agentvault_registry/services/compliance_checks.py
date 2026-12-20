"""V0679 79-CD0 (order gwo_5acd5c0efaf669d52f82994c; sessionlogs2026/DESIGN_2026-11-28_COMPLIANCE_POLL.md section 1): the compliance poll's
shared frame for the checks that come after `policy_hash`.

The poll's cycle (background_tasks/compliance_poller.py) keeps today's check, `policy_hash`, exactly as it was (its events, its failure
count, its quarantine). After it the cycle runs `run_checks` over `CHECKS`, a list of small check classes. 79-CD0 registers NONE: each check
is its own order (79-CDL, 79-CDW, ...), which adds its class to `CHECKS`. So this module reads nothing and acts on nothing until then.

A check (`Check`):
  name           a short name; the key of its mode, its readings and its last cycle
  runs_here()    (True, "") or (False, why): where a check runs is its own rule (section 1.3), never only IS_CENTRAL_REGISTRY
  subjects(db)   what it reads about (a peer, a held certificate, an organization ...)
  read(db, s)    one Reading about one subject
  act(db, r, changed=...)   what it does about a drift, only in `enforcing`; returns the act's name, or None when it did nothing
  cleared(db, r, previous=...)   V0679 79-CDL: what it does when a reading clears (ok or not_applicable after an alarm), only in
                 `enforcing`; returns the act's name or None (the default does nothing)

A reading (`Reading`) has one shape: a state, what it saw (`saw`, values read from named sources) and, for `unreadable` only,
`could_not_read`: the source that did not answer and how it failed (an HTTP status, an error class, a stale clock), never why.
  ok              read, and nothing to say
  drift           read, and it differs from what it should be (the reading names its value; the row keeps the previous one)
  soon            read, and a clock will make it drift if nothing changes (never an act)
  unreadable      the source could not be read: never ok and never drift; it never acts
  not_applicable  the check does not apply to this subject
The two are kept apart down to the table: a check constraint holds `could_not_read` set exactly when the state is unreadable.

The cycle, per check:
  - its mode (registry_operating_state.compliance_check_modes[name], absent = off): off reads nothing; dry_run reads and records;
    enforcing also calls `act` on a drift. The master (compliance_enforcement_mode) off stops the whole poll, as before.
  - runs_here false: skipped, saying why; nothing is read.
  - each subject's reading is stored as the latest per (check, subject) in compliance_check_readings. A change of state emits ONE event,
    an unchanged reading none:
      drift -> ComplianceCheckDrift, soon -> ComplianceCheckSoon, unreadable -> ComplianceCheckUnreadable,
      ok or not_applicable after drift, soon or unreadable -> ComplianceCheckCleared.
    A first reading that is ok or not_applicable emits nothing (it changes no one's picture).
  - one check failing never costs the cycle or another check: a read that raises becomes that subject's `unreadable` reading (naming
    the error class), and a check whose subjects cannot be listed records an error for itself and the next check runs.
  - its last cycle is kept (registry_operating_state.compliance_check_last_cycles[name]) and the metrics are set:
    compliance_check_readings{check,state}, compliance_check_last_cycle_unixtime{check}, compliance_check_acts_total{check,act}.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

POLICY_HASH = "policy_hash"          # today's check: it lives in the poller itself and follows the master mode
STATES = ("ok", "drift", "soon", "unreadable", "not_applicable")
ALARM_STATES = ("drift", "soon", "unreadable")
QUIET_STATES = ("ok", "not_applicable")
MODES = ("off", "dry_run", "enforcing")
SUBJECTS_SHOWN = 200                 # the longest list of readings the admin route answers per check
DEFAULT_INTERVAL_SECONDS = 6 * 3600  # V0679 79-CD1 (Q6): every check every 6 h unless it declares its own cadence
MIN_INTERVAL_SECONDS = 60
COULD_NOT_READ_MAX = 500

try:  # pragma: no cover - metrics are best effort
    from prometheus_client import Counter as _Counter, Gauge as _Gauge
    CHECK_READINGS = _Gauge("compliance_check_readings", "Subjects of each compliance check by the state of its latest reading",
                            labelnames=["check", "state"], multiprocess_mode="livemostrecent")
    CHECK_LAST_CYCLE_UNIXTIME = _Gauge("compliance_check_last_cycle_unixtime",
                                       "Unix time of the most recent completed cycle of each compliance check",
                                       labelnames=["check"], multiprocess_mode="max")
    CHECK_ACTS_TOTAL = _Counter("compliance_check_acts_total", "Acts a compliance check made in enforcing mode",
                                labelnames=["check", "act"])
except Exception:  # pragma: no cover
    CHECK_READINGS = CHECK_LAST_CYCLE_UNIXTIME = CHECK_ACTS_TOTAL = None


class ReadingError(ValueError):
    """A reading that breaks the one shape (a state outside STATES, could_not_read on a readable state, or none on an unreadable one)."""


@dataclass(frozen=True)
class Subject:
    kind: str
    id: str
    name: Optional[str] = None


@dataclass
class Reading:
    check: str
    subject: Subject
    state: str
    saw: Dict[str, Any] = field(default_factory=dict)
    could_not_read: Optional[str] = None

    def __post_init__(self) -> None:
        if self.state not in STATES:
            raise ReadingError(f"a reading's state is one of {', '.join(STATES)}, not {self.state!r}")
        if self.state == "unreadable":
            if not (isinstance(self.could_not_read, str) and self.could_not_read.strip()):
                raise ReadingError("an unreadable reading names the source that did not answer and how it failed")
            self.could_not_read = self.could_not_read.strip()[:COULD_NOT_READ_MAX]
        elif self.could_not_read is not None:
            raise ReadingError(f"a reading that is {self.state} was read: could_not_read belongs to unreadable only")
        if not isinstance(self.saw, dict):
            raise ReadingError("saw is a mapping of what was read")
        json.dumps(self.saw, sort_keys=True, default=str)   # what was read is stored as JSON: a value that cannot be is refused here


def unreadable(check: str, subject: Subject, source: str, how: str, saw: Optional[Dict[str, Any]] = None) -> Reading:
    """The one way to say a source could not be read: which source, and how it failed (never why)."""
    return Reading(check, subject, "unreadable", dict(saw or {}), f"{source}: {how}")


class Check:
    """One check after policy_hash (see the module docstring). A subclass sets `name` and implements subjects and read.
    `interval_seconds` (V0679 79-CD1, Q6) is its cadence: it never runs again before that much time has passed since it last ran."""
    name: str = ""
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    # V0679 79-CDA: a PRIVATE check's readings never leave this registry: the frame emits no event for it (an operator's events land on its
    # parent's EventStore) and sets no per-state gauge; its readings stay in this registry's own table, read by its own admins.
    private: bool = False

    def runs_here(self) -> Tuple[bool, str]:
        return True, ""

    async def subjects(self, db: Any) -> List[Subject]:  # pragma: no cover - every check implements it
        raise NotImplementedError

    async def read(self, db: Any, subject: Subject) -> Reading:  # pragma: no cover - every check implements it
        raise NotImplementedError

    async def act(self, db: Any, reading: Reading, *, changed: bool) -> Optional[str]:
        return None

    async def cleared(self, db: Any, reading: Reading, *, previous: Optional[str]) -> Optional[str]:
        return None


# Each check's own order adds its class here (79-CDL, 79-CDW, 79-CDP, 79-CDA, 79-CDC, 79-CDB). 79-CD0 registered none; each check's
# module registers itself (see the import at the end of this module).
CHECKS: List[Check] = []

# V0679 79-CDP2: the registry's own order of its checks, the design's build order. CHECKS is kept in it whichever module is imported first
# (a test or a shard that imports one check's module first must read the same list as the app).
BUILD_ORDER = ("licence", "regulator_withdrawals", "residency", "audit_grants", "regulator_certificates", "regulator_binding")


def _build_rank(check: Check) -> Tuple[int, str]:
    return (BUILD_ORDER.index(check.name) if check.name in BUILD_ORDER else len(BUILD_ORDER), check.name)


def register(check: Check) -> None:
    """Add a check once, keeping CHECKS in BUILD_ORDER (a name outside it after those, by name)."""
    if not check.name or any(c.name == check.name for c in CHECKS):
        return
    CHECKS.append(check)
    CHECKS.sort(key=_build_rank)


def known(checks: Optional[Iterable[Check]] = None) -> Dict[str, Check]:
    return {c.name: c for c in (CHECKS if checks is None else checks) if c.name}


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _iso(v: Optional[_dt.datetime]) -> Optional[str]:
    return v.isoformat() if v else None


def interval_of(check: Any) -> int:
    """A check's cadence in seconds: its own interval_seconds, never below MIN_INTERVAL_SECONDS; a value it cannot read is the default."""
    try:
        v = int(getattr(check, "interval_seconds", DEFAULT_INTERVAL_SECONDS))
    except (TypeError, ValueError):
        v = DEFAULT_INTERVAL_SECONDS
    return max(MIN_INTERVAL_SECONDS, v)


def _ran_at(entry: Any) -> Optional[_dt.datetime]:
    """When a check last READ (its last cycle that had counts or an error), from its compliance_check_last_cycles entry."""
    raw = (entry or {}).get("ran_at") if isinstance(entry, dict) else None
    try:
        v = _dt.datetime.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None
    return v if v is None or v.tzinfo else v.replace(tzinfo=_dt.timezone.utc)


def due_at(check: Any, cycles: Optional[Dict[str, Any]], now: _dt.datetime) -> _dt.datetime:
    """When the check is next due: its last read plus its interval; now when it never read."""
    ran = _ran_at((cycles or {}).get(check.name))
    return now if ran is None else ran + _dt.timedelta(seconds=interval_of(check))


def next_wake(modes: Optional[Dict[str, Any]], cycles: Optional[Dict[str, Any]], now: _dt.datetime,
              checks: Optional[List[Check]] = None) -> Optional[_dt.datetime]:
    """The earliest time a check whose mode is not off is due; None when no check would read (none registered, or all off)."""
    checks = CHECKS if checks is None else checks
    times = [due_at(c, cycles, now) for c in checks if c.name and mode_of(modes, c.name) != "off"]
    return min(times) if times else None


def shortest_interval(checks: Optional[List[Check]] = None) -> Optional[int]:
    """The shortest cadence among the registered checks (the longest the loop sleeps while a check's mode may be switched on), or None."""
    checks = CHECKS if checks is None else checks
    return min((interval_of(c) for c in checks if c.name), default=None)


def mode_of(modes: Optional[Dict[str, Any]], name: str) -> str:
    """A check's mode from compliance_check_modes; absent or a value it does not know = off."""
    v = (modes or {}).get(name)
    return v if v in MODES else "off"


async def state_row(db: Any) -> Any:
    from sqlalchemy import select
    from ..models import REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    return (await db.execute(select(RegistryOperatingState).where(RegistryOperatingState.id == REGISTRY_STATE_SINGLETON_ID))).scalar_one_or_none()


def event_for(previous: Optional[str], state: str) -> Optional[str]:
    """The event a change of state emits, or None. An unchanged state emits none; a first quiet reading emits none."""
    if previous == state:
        return None
    if state == "drift":
        return "ComplianceCheckDrift"
    if state == "soon":
        return "ComplianceCheckSoon"
    if state == "unreadable":
        return "ComplianceCheckUnreadable"
    if state in QUIET_STATES and previous in ALARM_STATES:
        return "ComplianceCheckCleared"
    return None


async def record(db: Any, reading: Reading, now: Optional[_dt.datetime] = None) -> Tuple[Any, Optional[str]]:
    """Store the reading as the latest for its (check, subject); returns (row, the previous state or None on a first reading).
    On a change of state the row keeps what it read before (previous_state, previous_saw, previous_could_not_read, previous_at) and
    `since` moves; an unchanged state moves only `at` and what was read."""
    from sqlalchemy import select
    from ..models import ComplianceCheckReading
    now = now or _now()
    s = reading.subject
    row = (await db.execute(select(ComplianceCheckReading).where(
        ComplianceCheckReading.check_name == reading.check, ComplianceCheckReading.subject_kind == s.kind,
        ComplianceCheckReading.subject_id == s.id).with_for_update())).scalar_one_or_none()
    if row is None:
        row = ComplianceCheckReading(check_name=reading.check, subject_kind=s.kind, subject_id=s.id, subject_name=s.name,
                                     state=reading.state, saw=reading.saw, could_not_read=reading.could_not_read, since=now, at=now)
        db.add(row)
        await db.flush()
        return row, None
    previous = row.state
    if previous != reading.state:
        row.previous_state, row.previous_saw = row.state, row.saw
        row.previous_could_not_read, row.previous_at = row.could_not_read, row.at
        row.since = now
    row.state, row.saw, row.could_not_read, row.at = reading.state, reading.saw, reading.could_not_read, now
    if s.name:
        row.subject_name = s.name
    await db.flush()
    return row, previous


def row_view(row: Any) -> Dict[str, Any]:
    v = {"check": row.check_name, "subject": {"kind": row.subject_kind, "id": row.subject_id, "name": row.subject_name},
         "state": row.state, "saw": row.saw or {}, "could_not_read": row.could_not_read, "since": _iso(row.since), "at": _iso(row.at),
         "previous": ({"state": row.previous_state, "saw": row.previous_saw, "could_not_read": row.previous_could_not_read,
                       "at": _iso(row.previous_at)} if row.previous_state else None)}
    v["sentence"] = sentence(v)
    return v


def _said(saw: Optional[Dict[str, Any]]) -> str:
    if not saw:
        return "nothing recorded"
    return "; ".join(f"{k} {json.dumps(saw[k], sort_keys=True, default=str)}" for k in sorted(saw))


def sentence(v: Dict[str, Any]) -> str:
    """What a reading says (design section 1.6): what it read, and what it read before. Never a cause."""
    subj = (v.get("subject") or {})
    who = subj.get("name") or subj.get("id") or "?"
    prev = v.get("previous") or None
    before = (f"at {prev['at']} it was {prev['state']}"
              + (f" ({prev['could_not_read']})" if prev.get("could_not_read") else f" ({_said(prev.get('saw'))})")) if prev else \
        "this is the first reading"
    st = v.get("state")
    if st == "unreadable":
        return f"{who}: could not read {v.get('could_not_read')}; {before}."
    if st == "drift":
        return f"{who}: read {_said(v.get('saw'))}; {before}."
    if st == "soon":
        return f"{who}: read {_said(v.get('saw'))}; not a drift yet; {before}."
    if st == "not_applicable":
        return f"{who}: the check does not apply ({_said(v.get('saw'))})."
    return f"{who}: read {_said(v.get('saw'))}."


def idempotency_key(event_type: str, check: str, data: Dict[str, Any]) -> str:
    """One key per change of state (the check, the subject, the new state and when it began): a retried emit is the same event."""
    subj = data.get("subject") or {}
    return f"compliance-check:{event_type}:{check}:{subj.get('kind')}:{subj.get('id')}:{data.get('state')}:{data.get('since')}"[:255]


async def _emit(event_type: str, check: str, data: Dict[str, Any]) -> None:
    """One literal emit per event type, so the event census reads each one; each keyed (idempotency_key)."""
    from ..event_emitter import get_event_emitter
    key = idempotency_key(event_type, check, data)
    try:
        emitter = get_event_emitter()
        if event_type == "ComplianceCheckDrift":
            await emitter.emit(event_type="ComplianceCheckDrift", aggregate_id=check, aggregate_type="ComplianceCheck", data=data,
                               idempotency_key=key)
        elif event_type == "ComplianceCheckSoon":
            await emitter.emit(event_type="ComplianceCheckSoon", aggregate_id=check, aggregate_type="ComplianceCheck", data=data,
                               idempotency_key=key)
        elif event_type == "ComplianceCheckUnreadable":
            await emitter.emit(event_type="ComplianceCheckUnreadable", aggregate_id=check, aggregate_type="ComplianceCheck", data=data,
                               idempotency_key=key)
        elif event_type == "ComplianceCheckCleared":
            await emitter.emit(event_type="ComplianceCheckCleared", aggregate_id=check, aggregate_type="ComplianceCheck", data=data,
                               idempotency_key=key)
    except Exception as exc:  # noqa: BLE001 - an event that cannot be written never costs the reading
        logger.warning("[ComplianceChecks] %s for %s not emitted (non-fatal): %s", event_type, check, type(exc).__name__)


async def record_one(db: Any, reading: Reading, *, mode: str, now: Optional[_dt.datetime] = None) -> Tuple[Any, Optional[str]]:
    """V0679 79-CDQ: one reading recorded outside `run_checks` (policy_hash's, one per peer): stored, committed, then its one event when
    its state changed (the same rule as every check). Returns (row, the previous state)."""
    row, previous = await record(db, reading, now)
    await db.commit()
    ev = event_for(previous, reading.state)
    if ev:
        await _emit(ev, reading.check, {"mode": mode, **row_view(row)})
    return row, previous


def _counts() -> Dict[str, int]:
    return {**{s: 0 for s in STATES}, "acted": 0, "would_act": 0, "act_failed": 0}


async def _cycle_check(db: Any, check: Check, mode: str, now: _dt.datetime, events: List[Tuple[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """One check's cycle. The events of its changes of state are collected in `events` and emitted only after the readings commit."""
    name = check.name
    try:
        here, why = check.runs_here()
    except Exception as exc:  # noqa: BLE001
        here, why = False, f"runs_here raised {type(exc).__name__}"
    if not here:
        return {"mode": mode, "skipped": why or "does not run on this registry"}
    try:
        subjects = list(await check.subjects(db))
    except Exception as exc:  # noqa: BLE001 - the next check still runs
        logger.warning("[ComplianceChecks] %s: its subjects could not be listed: %s", name, type(exc).__name__)
        return {"mode": mode, "error": f"listing its subjects raised {type(exc).__name__}"}
    counts = _counts()
    for subj in subjects:
        try:
            reading = await check.read(db, subj)
            if not isinstance(reading, Reading) or reading.check != name or reading.subject != subj:
                reading = unreadable(name, subj, "the check", "answered a reading that is not about this check and subject")
        except Exception as exc:  # noqa: BLE001 - a read that raises is that subject's unreadable reading
            reading = unreadable(name, subj, "the check's read", f"raised {type(exc).__name__}")
        row, previous = await record(db, reading, now)
        counts[reading.state] += 1
        ev = event_for(previous, reading.state)
        if ev and not getattr(check, "private", False):
            events.append((ev, {"mode": mode, **row_view(row)}))
        if ev == "ComplianceCheckCleared" and mode == "enforcing":   # V0679 79-CDL: a clear may be said too, only in enforcing
            try:
                act = await check.cleared(db, reading, previous=previous)
            except Exception as exc:  # noqa: BLE001
                counts["act_failed"] += 1
                logger.warning("[ComplianceChecks] %s: its clear on %s raised %s", name, subj.id, type(exc).__name__)
                act = None
            if act:
                counts["acted"] += 1
                if CHECK_ACTS_TOTAL is not None:
                    CHECK_ACTS_TOTAL.labels(check=name, act=str(act)[:48]).inc()
        if reading.state == "drift":
            if mode == "enforcing":
                try:
                    act = await check.act(db, reading, changed=previous != "drift")
                except Exception as exc:  # noqa: BLE001
                    counts["act_failed"] += 1
                    logger.warning("[ComplianceChecks] %s: its act on %s raised %s", name, subj.id, type(exc).__name__)
                    act = None
                if act:
                    counts["acted"] += 1
                    if CHECK_ACTS_TOTAL is not None:
                        CHECK_ACTS_TOTAL.labels(check=name, act=str(act)[:48]).inc()
            else:
                counts["would_act"] += 1
    return {"mode": mode, "counts": counts}


async def run_checks(db: Any, master_mode: str, *, checks: Optional[List[Check]] = None, now: Optional[_dt.datetime] = None) -> Dict[str, Any]:
    """One cycle of every registered check (after policy_hash). Returns {name: what its cycle did}; {} when no check is registered, so the
    cycle's summary is unchanged. The master mode off reads nothing (the poller does not call this then either)."""
    checks = CHECKS if checks is None else checks
    if not checks or master_mode == "off":
        return {}
    now = now or _now()
    row = await state_row(db)
    modes = dict((row.compliance_check_modes if row is not None else None) or {})
    previous = dict((row.compliance_check_last_cycles if row is not None else None) or {})
    out: Dict[str, Any] = {}
    for check in checks:
        name = check.name
        mode = mode_of(modes, name)
        ran_before = (previous.get(name) or {}).get("ran_at") if isinstance(previous.get(name), dict) else None
        if mode != "off" and due_at(check, previous, now) > now:
            continue                       # V0679 79-CD1: not due yet; its last cycle stays as it was
        if mode == "off":
            out[name] = {"mode": "off", "skipped": "its mode is off"}
        else:
            events: List[Tuple[str, Dict[str, Any]]] = []
            try:
                out[name] = await _cycle_check(db, check, mode, now, events)
                await db.commit()
                for ev, data in events:          # after the commit: an event never names a reading that was not stored
                    await _emit(ev, name, data)
            except Exception as exc:  # noqa: BLE001 - one check failing never costs another
                logger.warning("[ComplianceChecks] %s: its cycle failed: %s", name, type(exc).__name__)
                try:
                    await db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                out[name] = {"mode": mode, "error": f"its cycle raised {type(exc).__name__}"}
        out[name]["at"] = now.isoformat()
        if "counts" in out[name] or "error" in out[name]:
            out[name]["ran_at"] = now.isoformat()          # it read (or tried to): its cadence counts from here
        elif ran_before:
            out[name]["ran_at"] = ran_before               # a skip (mode off, not here) keeps when it last read
        counts = out[name].get("counts")
        if counts and CHECK_READINGS is not None and not getattr(check, "private", False):
            for st in STATES:
                CHECK_READINGS.labels(check=name, state=st).set(counts.get(st, 0))
        if "error" not in out[name] and CHECK_LAST_CYCLE_UNIXTIME is not None:
            CHECK_LAST_CYCLE_UNIXTIME.labels(check=name).set(now.timestamp())
    row = await state_row(db)
    if row is not None:
        cycles = dict(row.compliance_check_last_cycles or {})
        cycles.update(out)
        row.compliance_check_last_cycles = cycles
        await db.commit()
    return out


async def set_mode(db: Any, name: str, mode: str, *, checks: Optional[Iterable[Check]] = None,
                   keep: Optional[Callable[[str, str], None]] = None) -> Tuple[str, str]:
    """Set one check's mode; returns (previous, new). Refuses policy_hash (it follows the master) and a name no check carries.
    `keep(previous, new)` adds the act's record to the same transaction when the mode changes (V0687 87-EV)."""
    if name == POLICY_HASH:
        raise ValueError("policy_hash follows the master mode: set it without `check`")
    if name not in known(checks):
        names = ", ".join(sorted(known(checks))) or "none is registered on this release"
        raise LookupError(f"no compliance check is named {name!r} (the checks: {names})")
    if mode not in MODES:
        raise ValueError(f"a check's mode is one of {', '.join(MODES)}")
    row = await state_row(db)
    if row is None:
        raise LookupError("the registry's operating state row is missing (migration 0007)")
    modes = dict(row.compliance_check_modes or {})
    previous = mode_of(modes, name)
    modes[name] = mode
    row.compliance_check_modes = modes
    if keep is not None and previous != mode:
        keep(previous, mode)
    await db.commit()
    return previous, mode


async def overview(db: Any, *, checks: Optional[Iterable[Check]] = None, master_mode: str = "off",
                   central: bool = False) -> List[Dict[str, Any]]:
    """Each check with its mode, where it runs, its last cycle, its counts by state and its readings in drift, soon or unreadable.
    policy_hash comes first: it follows the master mode, runs where IS_CENTRAL_REGISTRY is set, and its readings are the peer rows."""
    from sqlalchemy import func, select
    from ..models import ComplianceCheckReading
    row = await state_row(db)
    modes = dict((row.compliance_check_modes if row is not None else None) or {})
    cycles = dict((row.compliance_check_last_cycles if row is not None else None) or {})
    async def _readings(name: str) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
        counts = {s: 0 for s in STATES}
        for st, n in (await db.execute(select(ComplianceCheckReading.state, func.count()).where(
                ComplianceCheckReading.check_name == name).group_by(ComplianceCheckReading.state))).all():
            counts[st] = int(n)
        alarms = (await db.execute(select(ComplianceCheckReading).where(
            ComplianceCheckReading.check_name == name, ComplianceCheckReading.state.in_(ALARM_STATES))
            .order_by(ComplianceCheckReading.since.desc(), ComplianceCheckReading.id.desc()).limit(SUBJECTS_SHOWN))).scalars().all()
        return counts, [row_view(r) for r in alarms]

    ph_counts, ph_subjects = await _readings(POLICY_HASH)   # V0679 79-CDQ: one reading per peer since policy_hash records them
    out: List[Dict[str, Any]] = [{
        "name": POLICY_HASH, "built_in": True, "mode": master_mode, "runs_here": bool(central),
        "why_not_here": None if central else "it runs where IS_CENTRAL_REGISTRY is set",
        "last_cycle": cycles.get(POLICY_HASH), "counts": ph_counts, "subjects": ph_subjects,
        "readings_route": "/api/v1/admin/federation/compliance/overview",
    }]
    for name, check in sorted(known(checks).items()):
        try:
            here, why = check.runs_here()
        except Exception as exc:  # noqa: BLE001
            here, why = False, f"runs_here raised {type(exc).__name__}"
        counts, subjects = await _readings(name)
        out.append({"name": name, "built_in": False, "mode": mode_of(modes, name), "runs_here": bool(here),
                    "why_not_here": None if here else (why or "does not run on this registry"),
                    "last_cycle": cycles.get(name), "counts": counts, "subjects": subjects,
                    "readings_route": None})
    return out


# ── V0679 79-CDS (N1): an operator's summary, to its parent frame only ─────────────────────────────────────────────────────────────
NO_COUNTS = ("audit_grants",)        # its counts would say that an organization here is being audited: mode and last cycle only (Q5)
SUMMARY_MAX_CHECKS = 50
NAME_MAX = 64


def is_parent_frame_caller(spiffe_id: Optional[str]) -> bool:
    """True on a cloud operator (OPERATOR_DID set) for a caller in this operator's own trust domain that is not an operator's identity:
    its parent frame (an operator shares its parent's trust domain; a sibling operator presents spiffe://<td>/operator/<slug>). The
    other frame, which polls this operator too, is in another trust domain."""
    import os
    from . import federation_licence as fl
    from .code_passport import trust_domain_of
    if not (os.getenv("OPERATOR_DID") or "").strip():
        return False
    local = fl.local_trust_domain()
    sid = str(spiffe_id or "")
    return bool(local) and trust_domain_of(sid) == local and fl._operator_slug_from_spiffe(sid, local) is None


async def summary(db: Any, *, checks: Optional[Iterable[Check]] = None, now: Optional[_dt.datetime] = None) -> Dict[str, Any]:
    """The summary an operator answers its parent: the master mode and, per registered check, its mode, its last cycle and its counts by
    state (no counts for NO_COUNTS). Counts only: never a subject, never a sentence."""
    from sqlalchemy import func, select
    from ..models import ComplianceCheckReading
    row = await state_row(db)
    master = str(getattr(row, "compliance_enforcement_mode", None) or "off")
    modes = dict((row.compliance_check_modes if row is not None else None) or {})
    cycles = dict((row.compliance_check_last_cycles if row is not None else None) or {})
    out: Dict[str, Any] = {}
    for name in sorted(known(checks)):
        entry: Dict[str, Any] = {"mode": mode_of(modes, name), "last_cycle": _iso(_ran_at(cycles.get(name)))}
        if name not in NO_COUNTS:
            counts = {st: 0 for st in STATES}
            for st, n in (await db.execute(select(ComplianceCheckReading.state, func.count()).where(
                    ComplianceCheckReading.check_name == name).group_by(ComplianceCheckReading.state))).all():
                if st in counts:
                    counts[st] = int(n)
            entry["counts"] = counts
        out[name] = entry
    return {"at": (now or _now()).isoformat(), "master_mode": master, "checks": out}


def stored_summary(raw: Any) -> Optional[Dict[str, Any]]:
    """What a frame keeps of an operator's summary (it came from a peer): the known shape only, bounded, NO_COUNTS without counts.
    None when it is not a summary at all."""
    if not isinstance(raw, dict) or not isinstance(raw.get("checks"), dict):
        return None
    master = raw.get("master_mode") if raw.get("master_mode") in MODES else None
    at = str(raw.get("at"))[:40] if isinstance(raw.get("at"), str) else None
    out: Dict[str, Any] = {}
    for name, v in list(raw["checks"].items())[:SUMMARY_MAX_CHECKS]:
        if not isinstance(name, str) or not name or len(name) > NAME_MAX or not isinstance(v, dict):
            continue
        entry: Dict[str, Any] = {"mode": v.get("mode") if v.get("mode") in MODES else None,
                                 "last_cycle": str(v.get("last_cycle"))[:40] if isinstance(v.get("last_cycle"), str) else None}
        counts = v.get("counts")
        if name not in NO_COUNTS and isinstance(counts, dict):
            entry["counts"] = {st: int(counts[st]) for st in STATES
                               if isinstance(counts.get(st), int) and not isinstance(counts.get(st), bool) and 0 <= counts[st] < 10**9}
        out[name] = entry
    return {"at": at, "master_mode": master, "checks": out}


# The checks this registry runs: each check's module registers itself when imported, in BUILD_ORDER (whichever of the two
# modules is imported first, every name here is defined before the check's class is). V0679 79-CDL: `licence`; 79-CDW:
# `regulator_withdrawals`.
from . import compliance_check_licence as _licence  # noqa: E402,F401
from . import compliance_check_regulator_withdrawals as _withdrawals  # noqa: E402,F401  (V0679 79-CDW)
from . import compliance_check_residency as _residency  # noqa: E402,F401  (V0679 79-CDP)
from . import compliance_check_audit_grants as _audit_grants  # noqa: E402,F401  (V0679 79-CDA)
from . import compliance_check_regulator_certificates as _regulator_certificates  # noqa: E402,F401  (V0679 79-CDC)
from . import compliance_check_regulator_binding as _regulator_binding  # noqa: E402,F401  (V0679 79-CDB)
