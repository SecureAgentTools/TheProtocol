"""The runtime: sources -> mappings -> the durable outbox -> actions and sinks, under one agent identity.

    a source yields a Record --> each mapping that takes it --> a row in the outbox (its exactly-once key) --> the
    source's cursor moves (committed) --> the dispatcher sends the row: an action's one call on TheProtocol, or a sink's
    one delivery --> done, retried with backoff, or dead (a refusal, with the other side's answer)

The record's key is hash(source, record id, mapping name, mapping version), so a record read twice is sent once, and a
row whose call was sent but whose answer was lost (a crash, a timeout) is sent again with the same Idempotency-Key, which
the registry answers as a repeat. A dry run maps into an outbox in memory, asks every action and sink for what it would
send and moves no cursor. The switches (a pause, per mapping or for the whole proxy, and the breakers) live in the
outbox file, so `tp-proxy pause`, `resume` and `replay` act on a proxy that is running.
"""
from __future__ import annotations

import asyncio
import collections
import dataclasses
import json
import logging
import random
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Tuple

import httpx

from .identity import Identity, IdentityError, problem_type
from .mapping import _MISSING as _NO_VALUE, apply, key_for, lookup, takes
from .outbox import Outbox, PluginState, Row
from .plugins import Action, Event, Outcome, PluginError, Record, Refused, Retry, Source, load
from .registry import RegistryClient
from .spec import PARK_MACHINE_NODES, TP_SOURCES, MappingSpec, Spec
from .summarize import Summarizer

log = logging.getLogger("theprotocol.proxy")

DEFAULT_RETRY = {"first_s": 2.0, "max_s": 300.0, "attempts": 8}
DEFAULT_BREAKER = {"refusals": 5, "failures": 10, "cooldown_s": 30.0}
DEFAULT_LISTEN = "127.0.0.1:9108"
# V0683 83-PH: the clock (above this offset /health says degraded) and the evidence anchors
EVIDENCE_PROBE_S = (30.0, 5.0)     # how often the evidence's folder is checked: while it can be written, while it cannot
EVIDENCE_PER_MINUTE = 120          # lines of one class in a minute; more are counted, and the next line says how many
EVIDENCE_WAITING = 1000            # lines that wait while the evidence cannot be written; more are counted as lost
STOP_WAIT_S = 15.0         # what a stop gives each of its last writes: the park outcomes, the evidence's lines, the anchor
CLOCK_MAX_OFFSET_MS = 2000
ANCHOR_EVERY_S = 3600
ANCHOR_MAX_OFFSET_MS = 86_400_000      # the largest offset the registry's anchor and report take
# the registry's words for an anchor it did not take (services/evidence_anchors); any other failure counts "not_taken"
ANCHOR_REFUSALS = ("malformed", "names_another_agent", "signature", "public_key_needed", "key_id_not_of_public_key",
                   "key_retired", "key_in_force", "seq_not_rising", "rate", "not_verified", "agent_can_report", "off")
# the token-less route's typed answers: the registry takes no anchor at all, or the agent can report (its anchor goes
# with the status report)
_SIGNED_CODES = {"anchors_off": "off", "anchor_with_report": "agent_can_report"}
# V0683 83-PH: the park loop. The two problem types that say the registry holds the agent suspended or revoked (a
# refusal of any other type, and no answer, say nothing about park: could not verify)
PARK_TYPES = ("https://docs.theprotocol.cloud/errors/agent_suspended",
              "https://docs.theprotocol.cloud/errors/agent_revoked")
PARK_EVENT = "agent.safe_park_requested"
MACHINE_STATES = ("idle", "working", "park_requested", "parked", "offline")
PARK_REPEAT_S = 30.0
PARK_COALESCE_S = 2.0          # a reconnect this soon after a request that reached the lane is answered by that request
PARK_REPORT_EVERY_S = 30.0     # the status report's interval with the park loop on, when the spec names none
REPORT_FLOOR_S = 2.0           # a status report asked for at once still comes no sooner than this after the last
_FRACTION = re.compile(r"\.(\d+)")


def _stamp(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(v: Any) -> Optional[float]:
    """Epoch seconds from a time a record or an event names: ISO 8601 (with its offset; one without is UTC), or epoch
    seconds or milliseconds. None when it names none."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) / 1000.0 if v > 1e11 else float(v)
    if not isinstance(v, str) or not v.strip():
        return None
    text = _FRACTION.sub(lambda m: "." + (m.group(1) + "000000")[:6], v.strip().replace("Z", "+00:00"), count=1)
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (d if d.tzinfo is not None else d.replace(tzinfo=timezone.utc)).timestamp()


def _fill(node: Any, rid: str) -> Any:
    """The park request's payload with the text {park_id} replaced by the request's own id, wherever it stands."""
    if isinstance(node, str):
        return node.replace("{park_id}", rid)
    if isinstance(node, Mapping):
        return {k: _fill(v, rid) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill(v, rid) for v in node]
    return node


# ── what a plugin is handed ──────────────────────────────────────────────────────────────────────────────────────────

class OverlayState:
    """A dry run's state: reads the real file's values, keeps its own writes in memory (the real cursor never moves)."""

    def __init__(self, base: Optional[Outbox], scope: str):
        self._base, self._scope, self._mem = base, scope, {}

    async def get(self, key: str, default: Any = None) -> Any:
        if key in self._mem:
            return json.loads(self._mem[key])
        return self._base.state_get(self._scope, key, default) if self._base is not None else default

    async def set(self, key: str, value: Any) -> None:
        self._mem[key] = json.dumps(value, default=str)


class CoreContext:
    """The ProxyContext the core hands a plugin."""

    def __init__(self, *, proxy_name: str, agent_did: str, registry_url: str, dry_run: bool, logger: logging.Logger,
                 state: Any, secret: Callable[[str], str], client: Optional[RegistryClient], kind: str, name: str,
                 base_dir: Optional[str] = None, offset: Optional[Callable[[], Optional[float]]] = None,
                 refused: Optional[Callable[[str, str, Dict[str, Any]], None]] = None,
                 ready: Optional[Callable[..., Tuple[bool, str]]] = None,
                 count: Optional[Callable[..., None]] = None):
        self.proxy_name, self.agent_did, self.registry_url = proxy_name, agent_did, registry_url
        self.dry_run, self.logger, self.state = dry_run, logger, state
        self._secret, self._client, self._kind, self._name = secret, client, kind, name
        # V0683 83-PH: the spec's folder (a plugin's relative file names are read from it) and the registry's clock
        # minus the proxy's, in milliseconds, once the runtime has measured it
        self.base_dir = base_dir
        self._offset = offset
        self._refused = refused
        self._ready = ready
        self._count = count

    def count(self, metric: str, **labels: str) -> None:
        """V0683 83-PB: a counter on the proxy's metrics, labelled with this plugin's name."""
        if self._count is not None:
            self._count(metric, **{self._kind: self._name, **labels})

    def machine_ready(self, *, max_age_s: float = 60.0, min_charge: Optional[float] = None) -> Tuple[bool, str]:
        """V0683 83-PB: whether the machine can take paid work now, from what the proxy last read of it, and why not
        (the reason is for the box's own log: a caller is told only available or not)."""
        if self._ready is None:
            return False, "this proxy reads no machine state"
        return self._ready(max_age_s=max_age_s, min_charge=min_charge)

    def refused(self, why: str, **detail: Any) -> None:
        """V0683 83-PH: a source says it refused what it was handed (a signature that fails, a body it cannot read, a
        topic no filter names); the core writes it to the evidence when the spec records source_refused."""
        if self._refused is not None:
            self._refused(self._name, why, detail)

    def secret(self, ref: str) -> str:
        return self._secret(ref)

    def clock_offset_ms(self) -> Optional[float]:
        return self._offset() if self._offset is not None else None

    async def call(self, method: str, path: str, *, json: Any = None, params: Optional[Mapping[str, Any]] = None,
                   idempotency_key: Optional[str] = None, headers: Optional[Mapping[str, str]] = None) -> httpx.Response:
        if self._kind == "source":
            raise PluginError(f"the source {self._name!r} called {method} {path}: a source only reads its own system")
        if self._client is None:  # pragma: no cover - every action and sink is given one
            raise PluginError("this context has no registry")
        return await self._client.call(method, path, json=json, params=params, idempotency_key=idempotency_key,
                                       headers=headers, dry_run=self.dry_run)


# ── the breaker and the limits ───────────────────────────────────────────────────────────────────────────────────────

class Breaker:
    """Stops one mapping after repeated failed calls, and says why.

    Refusals (answers a retry will not change) in a row: the mapping stops until `tp-proxy resume` (someone must fix
    what the other side refuses). Transient failures in a row: the mapping cools down and tries one call again after
    the cooldown, which doubles each time it trips again, up to the retry ceiling. Its state is the switch
    `breaker:<mapping>` in the outbox file, so a restart keeps a stopped mapping stopped and `resume` reaches a running
    proxy."""

    def __init__(self, outbox: Outbox, mapping: str, *, refusals: int, failures: int, cooldown_s: float,
                 max_s: float, clock: Callable[[], float] = time.time):
        self._o, self.mapping = outbox, mapping
        self.max_refusals, self.max_failures = int(refusals), int(failures)
        # a cooldown doubles each time it trips again, up to the retry ceiling (or the cooldown itself, if longer)
        self.cooldown_s, self.max_s, self._clock = float(cooldown_s), max(float(max_s), float(cooldown_s)), clock
        self.refusals = self.failures = 0
        self._trips = 0
        self._open = False      # this breaker wrote its switch (so a switch that is gone was resumed by hand)

    @property
    def switch(self) -> str:
        return f"breaker:{self.mapping}"

    def state(self) -> Optional[Dict[str, Any]]:
        return self._o.switch(self.switch)

    def allows(self) -> bool:
        st = self.state()
        if st is None:
            if self._open:
                # resumed by hand (the switch it wrote is gone): start counting again
                self._open = False
                self._trips = self.refusals = self.failures = 0
            return True
        self._open = True       # a switch from before a restart counts as this breaker's
        until = st.get("until")
        return until is not None and self._clock() >= float(until)    # a cooled-down mapping tries one call

    def ok(self) -> None:
        self.refusals = self.failures = 0
        self._trips = 0
        self._open = False
        if self.state() is not None:
            self._o.set_switch(self.switch, None)

    def refused(self, why: str) -> bool:
        self.refusals += 1
        self.failures = 0
        if self.refusals >= self.max_refusals:
            self._o.set_switch(self.switch, {"state": "stopped", "why": why, "refusals": self.refusals,
                                             "since": self._clock(), "until": None})
            self._open = True
            return True
        return False

    def failed(self, why: str) -> bool:
        self.failures += 1
        st = self.state()
        if st is not None and st.get("until") is not None:
            # the one call after a cooldown failed too: cool down again, twice as long
            self._trip(why)
            return True
        if self.failures >= self.max_failures:
            self._trip(why)
            return True
        return False

    def _trip(self, why: str) -> None:
        self._trips += 1
        wait = min(self.max_s, self.cooldown_s * (2 ** (self._trips - 1)))
        self._o.set_switch(self.switch, {"state": "cooling", "why": why, "failures": self.failures,
                                         "since": self._clock(), "until": self._clock() + wait})
        self._open = True


class RateLimit:
    """At most `per_minute` calls in any 60 seconds."""

    def __init__(self, per_minute: float, clock: Callable[[], float] = time.time):
        self.per_minute, self._clock = float(per_minute), clock
        self._calls: Deque[float] = collections.deque()

    def take(self) -> Optional[float]:
        """None when a call may go now (it is counted); otherwise the seconds until one may."""
        now = self._clock()
        while self._calls and now - self._calls[0] >= 60.0:
            self._calls.popleft()
        if len(self._calls) < max(1, int(self.per_minute)):
            self._calls.append(now)
            return None
        return 60.0 - (now - self._calls[0])


# ── records and events as the outbox keeps them ──────────────────────────────────────────────────────────────────────

def record_doc(rec: Record) -> Dict[str, Any]:
    return {"record_id": rec.record_id, "source": rec.source, "payload": dict(rec.payload), "meta": dict(rec.meta),
            "observed_at": rec.observed_at.isoformat() if rec.observed_at else None}


def record_from(doc: Mapping[str, Any]) -> Record:
    at = doc.get("observed_at")
    return Record(record_id=str(doc["record_id"]), payload=doc.get("payload") or {}, source=doc.get("source") or "",
                  observed_at=datetime.fromisoformat(at) if at else datetime.now(timezone.utc),
                  meta=doc.get("meta") or {})


def event_from(row: Row, data: Mapping[str, Any]) -> Event:
    """The Event a sink receives for an outbound row: its identity from the record (the event source puts event_type,
    aggregate_id, occurred_at and ledger in the record's meta, or in its payload), its data from the mapping."""
    rec = row.record or {}
    meta, payload = rec.get("meta") or {}, rec.get("payload") or {}

    def pick(name: str, default: Any = None) -> Any:
        if meta.get(name) not in (None, ""):
            return meta[name]
        return payload.get(name, default) if isinstance(payload, Mapping) else default

    at = pick("occurred_at")
    try:
        occurred = datetime.fromisoformat(str(at).replace("Z", "+00:00")) if at else None
    except ValueError:
        occurred = None
    return Event(event_id=str(rec.get("record_id") or row.record_id), event_type=str(pick("event_type", row.mapping)),
                 aggregate_id=str(pick("aggregate_id", "")), data=dict(data), occurred_at=occurred,
                 ledger=dict(pick("ledger", {}) or {}))


def _outcome_doc(out: Outcome) -> Dict[str, Any]:
    return {"status": out.status, "detail": out.detail, "reference": out.reference, "data": dict(out.data)}


# ── the proxy ────────────────────────────────────────────────────────────────────────────────────────────────────────

class Proxy:
    """One spec, running."""

    def __init__(self, spec: Spec, *, dry_run: bool = False, transport: Optional[httpx.AsyncBaseTransport] = None,
                 clock: Callable[[], float] = time.time, report: Optional[Callable[[Dict[str, Any]], None]] = None,
                 identity: Optional[Identity] = None, logger: Optional[logging.Logger] = None,
                 service: Optional[bool] = None, poll_s: float = 1.0, report_every_s: Optional[float] = None,
                 park_repeat_s: Optional[float] = None):
        self.spec, self.dry_run, self._clock, self._report = spec, dry_run, clock, report
        self.log = logger or log
        self.poll_s = poll_s
        self.retry = {**DEFAULT_RETRY, **(spec.retry or {})}
        self.breaker_cfg = {**DEFAULT_BREAKER, **(spec.breaker or {})}
        svc = spec.service or {}
        self.service_enabled = (svc.get("enabled", True) if service is None else service)
        self.listen = svc.get("listen") or DEFAULT_LISTEN
        # V0664 (C2): the status report, opt-in: `service.report_every_s` (the argument is for tests and tools)
        self.report_every_s = float(report_every_s if report_every_s is not None else (svc.get("report_every_s") or 0))
        self._started_at: Optional[float] = None
        self._last_read: Dict[str, float] = {}
        self._report_task: Optional[asyncio.Task] = None
        self._report_warned_at: Optional[float] = None
        state_path = spec.state_path
        if dry_run:
            self.outbox = Outbox(":memory:")
            self._base = Outbox(state_path, readonly=True) if Path(state_path).exists() else None
        else:
            self.outbox = Outbox(state_path)
            self._base = None
        spec.use_keys()
        # V0664: a spec with no identity (system to system: sources to writer sinks; the spec refuses one that needs it)
        # runs with no Identity and no registry client: nothing in it calls TheProtocol, and a sink that tried would be
        # told the context has no registry
        self.identity: Optional[Identity] = identity or (
            Identity.of(spec, mtls=True, transport=transport, clock=clock) if spec.identity else None)
        self.client: Optional[RegistryClient] = (RegistryClient(self.identity, transport=transport)
                                                 if self.identity is not None else None)
        # V0683 83-PH: the registry's clock minus the proxy's (ms) as the control lane judges ages by it: None until
        # measured, and None while the measured offset is above clock_max_offset_ms
        self.clock_offset_ms: Optional[float] = None
        self.clock_max_offset_ms = int(svc.get("clock_max_offset_ms") or CLOCK_MAX_OFFSET_MS)
        self.clock: Optional[Dict[str, Any]] = None          # the last measurement {offset_ms, rtt_ms, measured_at}
        if self.identity is not None:
            self.identity.on_clock = self._on_clock
        # V0683 83-PH: the evidence anchors (service.anchors: {sink, every_s}); off when absent
        a = svc.get("anchors")
        self.anchors: Optional[Dict[str, Any]] = (
            {"sink": str(a["sink"]), "every_s": int(a.get("every_s") or ANCHOR_EVERY_S)} if a else None)
        self.anchor_state: Dict[str, Any] = {"last": None, "taken_seq": None}
        # what the registry last said about the agent (a status report's or a signed anchor's answer), for the park loop
        self.registry_state: Optional[Dict[str, Any]] = None
        self._anchor_task: Optional[asyncio.Task] = None
        # V0683 83-PH: the outbox's prune of done rows (spec outbox: {prune_done_after_s, prune_every_s}); off when absent
        ob = getattr(spec, "outbox", None) or {}
        self.prune_cfg: Optional[Dict[str, Any]] = (
            {"after_s": int(ob["prune_done_after_s"]), "every_s": int(ob.get("prune_every_s") or 3600)}
            if ob.get("prune_done_after_s") else None)
        self.prune_state: Dict[str, Any] = {"last_at": None, "pruned": 0}
        self._prune_task: Optional[asyncio.Task] = None
        # V0683 83-PH: a summarizer per mapping that names `summarize` (its open window is rebuilt from the ring)
        self.summarizers: Dict[str, Summarizer] = {m.name: Summarizer(m.name, m.source, m.summarize, self.outbox)
                                                   for m in spec.mappings if m.summarize}
        self._ring_dropped: Dict[str, int] = {name: 0 for name in self.summarizers}
        self._summarize_task: Optional[asyncio.Task] = None
        # V0683 83-PH: the evidence (spec `evidence`): the classes it records beside its deliveries, and, while it
        # cannot be written, no new work (every mapping but the evidence's own held; the park loop goes on)
        ev = getattr(spec, "evidence", None) or {}
        self.evidence_cfg: Optional[Dict[str, Any]] = (
            {"sink": ev["sink"], "record": list(ev.get("record") or ["delivered"]),
             "hold_work": bool(ev.get("hold_work", True))} if ev.get("sink") else None)
        self.evidence_down: Optional[Dict[str, Any]] = None
        self.evidence_probe_s: Tuple[float, float] = EVIDENCE_PROBE_S     # (while it can be written, while it cannot)
        self._evidence_task: Optional[asyncio.Task] = None
        self._evidence_queue: Deque[Event] = collections.deque()
        self._evidence_window: Dict[str, List[float]] = {}     # class -> [minute start, lines in it, suppressed]
        self._evidence_lost = 0
        self._evidence_wake = asyncio.Event()
        # V0683 83-PH: the model weights each guarded mapping's machine reported last (dispatch.reported)
        self._guards = [m for m in spec.mappings if m.dispatch]
        self._reported: Dict[Tuple[str, str], str] = {}
        # V0683 83-PH: the park loop (service.park), off when absent. `required` is the newest reading's (None before
        # the first); `last` the newest park request's outcome; `machine` the machine's state as last read
        pk = svc.get("park")
        self.park_cfg: Optional[Dict[str, Any]] = dict(pk) if pk else None
        self.park_repeat_s = float(park_repeat_s if park_repeat_s is not None
                                   else ((pk or {}).get("repeat_s") or PARK_REPEAT_S))
        self.park: Dict[str, Any] = {"required": None, "reading": None, "choice": None, "machine": None, "last": None,
                                     "declined": False, "requests": 0}
        self._park_read_at: Optional[float] = None
        self._park_sent: Optional[str] = None
        self._park_sent_at: Optional[float] = None
        self._park_order: Any = None
        self._park_seen_at: Optional[float] = None                # V0683 83-PB: when the machine was last read
        self._park_charge: Optional[float] = None
        self._park_fault = False                                  # V0683 83-PB: the machine reports a fatal error
        self._park_why: Optional[str] = None
        self._park_wake = asyncio.Event()
        self._park_task: Optional[asyncio.Task] = None
        self._park_writes: set = set()
        self._park_writes_closed = False
        self._registry_down = False
        self._report_now = asyncio.Event()
        if self.park_cfg is not None and report_every_s is None and not svc.get("report_every_s"):
            self.report_every_s = PARK_REPORT_EVERY_S
        self.report_floor_s = min(REPORT_FLOOR_S, self.report_every_s) if self.report_every_s > 0 else REPORT_FLOOR_S
        self.mappings: Dict[str, MappingSpec] = {m.name: m for m in spec.mappings}
        self._by_source: Dict[str, List[MappingSpec]] = collections.defaultdict(list)
        for m in spec.mappings:
            self._by_source[m.source].append(m)
        self.sources: Dict[str, Source] = {}
        self.targets: Dict[str, Any] = {}
        for kind, group in (("source", spec.sources), ("action", spec.actions), ("sink", spec.sinks)):
            for name, ps in group.items():
                cls = load(kind, ps.type)
                inst = cls(ps.config, self._context(kind, name))
                if kind == "source":
                    self.sources[name] = inst
                else:
                    self.targets[name] = inst
                    if kind == "sink" and callable(getattr(inst, "control", None)):
                        inst.on_control = (lambda result, sink=name: self._control_result(sink, result))
        if self.park_cfg is not None:
            park_sink = self.targets.get(self.park_cfg["sink"])
            check = getattr(park_sink, "check_control", None)
            wrong = check(self._park_instruction("tp-park-000000000000")) if callable(check) else None
            if wrong:
                raise PluginError(f"service.park: the sink {self.park_cfg['sink']!r} would refuse the park request: "
                                  f"{wrong}")
            if park_sink is not None and hasattr(park_sink, "on_control_up"):
                park_sink.on_control_up = self._park_reconnected
        self.limits: Dict[str, RateLimit] = {
            name: RateLimit(ps.per_minute, clock) for group in (spec.actions, spec.sinks)
            for name, ps in group.items() if ps.per_minute}
        self.breakers: Dict[str, Breaker] = {
            m.name: Breaker(self.outbox, m.name, refusals=self.breaker_cfg["refusals"],
                            failures=self.breaker_cfg["failures"], cooldown_s=self.breaker_cfg["cooldown_s"],
                            max_s=self.retry["max_s"], clock=clock) for m in spec.mappings}
        self.counters: Dict[Tuple[str, Tuple[Tuple[str, str], ...]], float] = collections.defaultdict(float)
        self._wake = asyncio.Event()
        self._tasks: List[asyncio.Task] = []
        self._stopping = False
        self._started = False
        self._stopped = False
        self._service = None
        self._svid_task: Optional[asyncio.Task] = None
        self.finished_sources: set = set()

    # ── helpers ───────────────────────────────────────────────────────────────────────────────────────────────────

    def _context(self, kind: str, name: str) -> CoreContext:
        scope = f"{kind}:{name}"
        state = OverlayState(self._base, scope) if self.dry_run else PluginState(self.outbox, scope)
        did = self.spec.identity.get("agent_did")
        return CoreContext(proxy_name=self.spec.name, agent_did=str(self.spec.value(did)) if did else "",
                           registry_url=self.spec.registry, dry_run=self.dry_run,
                           logger=self.log.getChild(f"{kind}.{name}"), state=state, secret=self.spec.secret,
                           client=None if kind == "source" else self.client, kind=kind, name=name,
                           base_dir=str(self.spec.base) if self.spec.base is not None else None,
                           offset=lambda: self.clock_offset_ms,
                           refused=(lambda n, why, detail: self._evidence("source_refused", {"source": n, "why": why,
                                                                                            **detail}))
                           if kind == "source" else None,
                           ready=self.machine_ready if kind == "source" and self.park_cfg is not None else None,
                           count=lambda metric, **labels: self.count(metric, **labels))

    def count(self, metric: str, n: float = 1.0, **labels: str) -> None:
        self.counters[(metric, tuple(sorted((k, str(v)) for k, v in labels.items())))] += n

    def _note(self, level: int, msg: str, **fields: Any) -> None:
        self.log.log(level, msg, extra={"proxy": fields})

    def backoff(self, attempts: int, after: Optional[float]) -> float:
        base = min(float(self.retry["max_s"]), float(self.retry["first_s"]) * (2 ** max(0, attempts - 1)))
        wait = base * (0.5 + random.random() / 2)          # jittered, so a crowd of rows does not retry in step
        return max(wait, float(after)) if after is not None else wait

    def paused(self, mapping: Optional[str] = None) -> bool:
        sw = self.outbox.switches() if not self.dry_run else {}
        if sw.get("pause"):
            return True
        return bool(mapping and sw.get(f"pause:{mapping}"))

    # ── inbound: a record into the outbox ────────────────────────────────────────────────────────────────────────

    async def ingest(self, source: str, rec: Record) -> List[str]:
        """Each mapping that takes the record writes its row (durably) and answers its key; a record already there is
        not written twice. A record a mapping cannot map is a dead row from the start, with the path it lacks."""
        if not isinstance(rec, Record):
            raise PluginError(f"the source {source!r} yielded a {type(rec).__name__}, not a Record")
        if not rec.source:
            rec = dataclasses.replace(rec, source=source)
        doc = record_doc(rec)
        if self.park_cfg is not None:
            self._park_observe(source, rec)
        for g in self._guards:
            rep = g.dispatch["reported"]
            if rep["source"] == source:
                v = lookup(doc, rep["path"])
                if isinstance(v, str) and v.strip():
                    self._reported[(source, rep["path"])] = v.strip().lower()
        keys = []
        for m in self._by_source.get(source, ()):
            if m.lane == "control":
                await self._control(source, m, rec)
                continue
            try:
                if not takes(m.when, rec):
                    continue
            except (ValueError, TypeError) as e:
                self._note(logging.WARNING, "the mapping's condition cannot be read", mapping=m.name, error=str(e))
                continue
            sm = self.summarizers.get(m.name)
            if sm is not None:
                # V0683 83-PH: the raw message stays on the box (the ring); only the summaries it closes are records
                self.count("tp_proxy_ring_records_total", mapping=m.name)
                keys.extend(self._summaries(sm, m, sm.add(doc, self._clock())))
                self._count_drops(m.name, sm)
                continue
            key = self._enqueue(source, m, rec, doc)
            if key is not None:
                keys.append(key)
        if keys:
            self._wake.set()
        return keys

    def _enqueue(self, source: str, m: MappingSpec, rec: Record, doc: Dict[str, Any]) -> Optional[str]:
        key = key_for(source, rec.record_id, m.name, m.version)
        mapped, error = None, None
        if m.key:
            # V0683 83-PH: the thing the record names is delivered once, however many records carry it
            named = lookup(doc, m.key)
            if named is _NO_VALUE or named is None or isinstance(named, (Mapping, list)) or str(named) == "":
                error = f"the mapping's key {m.key} names no value in this record"
            else:
                key = key_for(source, f"key:{named}", m.name, m.version)
        try:
            if error is None:
                mapped = apply(m.fields, rec)
        except Refused as e:
            error = e.detail
        if not self.outbox.enqueue(key=key, mapping=m.name, version=m.version, source=source, record_id=rec.record_id,
                                   action=m.action, record=doc, mapped=mapped, error=error, now=self._clock()):
            self.count("tp_proxy_records_repeated_total", source=source, mapping=m.name)
            return None
        self.count("tp_proxy_records_total", source=source, mapping=m.name)
        if error is not None:
            self.count("tp_proxy_dead_letters_total", mapping=m.name)
            self._note(logging.WARNING, "a record the mapping cannot map: to the dead letters", mapping=m.name,
                       key=key, record_id=rec.record_id, why=error)
            self._evidence("dead_letter", {"mapping": m.name, "key": key, "record_id": rec.record_id, "why": error})
        return key

    # ── the summarizer: fast data stays on the box (V0683 83-PH) ───────────────────────────────────────

    def _summaries(self, sm: Summarizer, m: MappingSpec, recs: List[Record]) -> List[str]:
        keys = []
        for srec in recs:
            key = self._enqueue(m.source, m, srec, record_doc(srec))
            sm.closed()
            self.count("tp_proxy_summaries_total", mapping=m.name, why=srec.payload["summary"]["why"])
            if key is not None:
                keys.append(key)
        return keys

    def _count_drops(self, name: str, sm: Summarizer) -> None:
        n = sm.dropped - self._ring_dropped[name]
        if n > 0:
            self.count("tp_proxy_ring_dropped_total", float(n), mapping=name)
            self._ring_dropped[name] = sm.dropped

    def summarize_tick(self) -> List[str]:
        """Close the windows whose time is up and keep each ring inside its age; answers the new keys."""
        keys: List[str] = []
        now = self._clock()
        for m in self.spec.mappings:
            sm = self.summarizers.get(m.name)
            if sm is None:
                continue
            keys.extend(self._summaries(sm, m, sm.tick(now)))
            self._count_drops(m.name, sm)
        if keys:
            self._wake.set()
        return keys

    async def _summarize_loop(self) -> None:
        every = min(1.0, max(0.05, self.poll_s))
        while True:
            try:
                self.summarize_tick()
            except Exception as e:  # noqa: BLE001 - the loop keeps closing windows
                self._note(logging.WARNING, "the summarizer's tick failed", error=str(e))
            await asyncio.sleep(every)

    # ── the control lane: now or never, never a row of the outbox (V0683 83-PH) ────────────────────────────────────

    async def _control(self, source: str, m: MappingSpec, rec: Record) -> None:
        """A signed event a control-lane mapping takes, handed to its sink's control lane at once: made on the registry's
        clock (the event's time), so its age is judged against it. Nothing is written to the outbox, so nothing replays."""
        try:
            if not takes(m.when, rec):
                return
        except (ValueError, TypeError) as e:
            self._note(logging.WARNING, "the mapping's condition cannot be read", mapping=m.name, error=str(e))
            return
        target = self.targets.get(m.action)
        if self.paused(m.name):
            self.count("tp_proxy_control_total", sink=m.action, result="dropped_paused")
            self._note(logging.WARNING, "control instruction not sent: the proxy is paused", mapping=m.name,
                       record_id=rec.record_id)
            return
        if self._work_held():
            self.count("tp_proxy_control_total", sink=m.action, result="held")
            self._note(logging.WARNING, "control instruction not sent: the evidence cannot be written", mapping=m.name,
                       record_id=rec.record_id)
            return
        try:
            mapped = apply(m.fields, rec)
        except Refused as e:
            self.count("tp_proxy_control_total", sink=m.action, result="refused")
            self._note(logging.WARNING, "a control instruction the mapping cannot map", mapping=m.name,
                       record_id=rec.record_id, why=e.detail)
            return
        meta = rec.meta or {}
        payload = rec.payload if isinstance(rec.payload, Mapping) else {}
        inst = {**dict(mapped), "made_at": meta.get("occurred_at") or payload.get("occurred_at"), "clock": "registry",
                "source": f"{source}:{rec.record_id}"}
        try:
            await target.control(inst)
        except Exception as e:  # noqa: BLE001 - a control lane that fails drops the instruction; it never stops the source
            self.count("tp_proxy_control_total", sink=m.action, result="failed")
            self._note(logging.ERROR, "the control lane failed: the instruction is dropped", mapping=m.name,
                       record_id=rec.record_id, why=f"{type(e).__name__}: {e}")

    def _control_result(self, sink: str, result: Mapping[str, Any]) -> None:
        outcome = str(result.get("result"))
        self.count("tp_proxy_control_total", sink=sink, result=outcome)
        level = logging.INFO if outcome in ("published", "waiting", "dry_run") else logging.WARNING
        self._note(level, f"control: {outcome}", sink=sink, topic=result.get("topic"), source=result.get("source"),
                   age_ms=result.get("age_ms"), why=result.get("detail"))
        src = result.get("source")
        if result.get("park") and isinstance(src, str) and src.startswith("park:"):
            self._park_lane(src[5:], outcome, result.get("detail"))
        elif outcome.startswith("dropped_") or outcome == "refused":
            self._evidence("control_dropped", {"sink": sink, "topic": result.get("topic"), "source": src,
                                               "result": outcome, "age_ms": result.get("age_ms"),
                                               "why": result.get("detail")})

    # ── the dispatcher ─────────────────────────────────────────────────────────────────────────────────────────────

    async def dispatch_once(self, *, limit: int = 50) -> int:
        """Send what is due (not paused, not stopped by a breaker, within the rate limits); answers how many were sent."""
        if self.paused():
            return 0
        held = self._held()
        sent = 0
        for row in self.outbox.due(limit=limit, now=self._clock(), skip_mappings=held):
            if self._work_held():
                break         # the evidence went down on an earlier row of this round
            m = self.mappings.get(row.mapping)
            if m is None:
                self.outbox.dead(row.key, f"the spec has no mapping {row.mapping!r} now")
                continue
            target = self.targets.get(row.action)
            if target is None:
                self.outbox.dead(row.key, f"the spec has no action or sink {row.action!r} now")
                continue
            if not self.breakers[m.name].allows():
                continue      # it tripped on an earlier row of this round
            lim = self.limits.get(row.action)
            if lim is not None and lim.take() is not None:
                continue      # the row stays due; the next round takes it
            sent += 1
            await self._send(row, m, target)
        return sent

    async def _send(self, row: Row, m: MappingSpec, target: Any) -> None:
        b = self.breakers[m.name]
        labels = {"mapping": m.name, "target": row.action}
        if m.dispatch is not None and not self.dry_run:
            why = self._dispatch_refusal(m)
            if why is not None:
                self.outbox.dead(row.key, why)
                self.count("tp_proxy_dispatch_refused_total", mapping=m.name)
                self.count("tp_proxy_dead_letters_total", mapping=m.name)
                self._note(logging.WARNING, "dispatch refused: to the dead letters", key=row.key, why=why, **labels)
                rep = m.dispatch["reported"]
                self._evidence("dispatch_refused", {"mapping": m.name, "key": row.key, "target": row.action, "why": why,
                                                    "certified": m.dispatch["weights_sha256"],
                                                    "reported": self._reported.get((rep["source"], rep["path"]))})
                self._evidence("dead_letter", {"mapping": m.name, "key": row.key, "record_id": row.record_id, "why": why})
                return
        try:
            mapped = row.mapped
            if mapped is None:
                # a replayed row the mapping could not map before: map it with the spec as it is now
                mapped = apply(m.fields, record_from(row.record))
                if not self.dry_run:
                    self.outbox.set_mapped(row.key, mapped)
            if isinstance(target, Action):
                out = await target.perform(mapped, key=row.key, dry_run=self.dry_run)
            else:
                out = await target.deliver(event_from(row, mapped), key=row.key, dry_run=self.dry_run)
            if not isinstance(out, Outcome):
                raise PluginError(f"{row.action!r} returned {type(out).__name__}, not an Outcome")
            if (out.status == "dry_run") != self.dry_run:
                raise PluginError(f"{row.action!r} answered {out.status!r} in a {'dry' if self.dry_run else 'real'} run")
        except Refused as e:
            self.outbox.dead(row.key, e.detail, answer=e.answer)
            self.count("tp_proxy_refused_total", **labels)
            self.count("tp_proxy_dead_letters_total", mapping=m.name)
            stopped = b.refused(e.detail)
            self._note(logging.WARNING, "refused: to the dead letters", key=row.key, why=e.detail, status=e.status,
                       stopped=stopped, **labels)
            if isinstance(target, Action):
                self._evidence("registry_refused", {"mapping": m.name, "key": row.key, "action": row.action,
                                                    "status": e.status, "why": e.detail})
            self._evidence("dead_letter", {"mapping": m.name, "key": row.key, "record_id": row.record_id,
                                           "why": e.detail})
            if stopped:
                self._evidence("breaker", {"mapping": m.name, "state": "stopped", "why": e.detail})
            return
        except PluginError as e:
            # a plugin that breaks the interface is not retried blindly: its row waits for a fix and a replay
            self.outbox.dead(row.key, f"plugin error: {e}")
            self.count("tp_proxy_dead_letters_total", mapping=m.name)
            stopped = b.refused(str(e))
            self._note(logging.ERROR, "plugin error: to the dead letters", key=row.key, why=str(e), **labels)
            self._evidence("dead_letter", {"mapping": m.name, "key": row.key, "record_id": row.record_id,
                                           "why": f"plugin error: {e}"})
            if stopped:
                self._evidence("breaker", {"mapping": m.name, "state": "stopped", "why": str(e)})
            return
        except Retry as e:
            self._failed(row, m, b, e.detail, e.after, labels)
            if self.evidence_cfg is not None and row.action == self.evidence_cfg["sink"]:
                self._evidence_failed(e.detail)
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - an unexpected error may pass: retried like a Retry, and counted
            self._failed(row, m, b, f"{type(e).__name__}: {e}", None, labels)
            if self.evidence_cfg is not None and row.action == self.evidence_cfg["sink"]:
                self._evidence_failed(f"{type(e).__name__}: {e}")
            return
        self.outbox.done(row.key, _outcome_doc(out))
        b.ok()
        self.count("tp_proxy_sent_total", outcome=out.status, **labels)
        if self._report is not None:
            self._report({"mapping": m.name, "target": row.action, "key": row.key, "record_id": row.record_id,
                          **_outcome_doc(out)})
        self._note(logging.INFO, "dry run: would send" if self.dry_run else "done", key=row.key,
                   reference=out.reference, **labels)

    def _failed(self, row: Row, m: MappingSpec, b: Breaker, why: str, after: Optional[float],
                labels: Dict[str, str]) -> None:
        attempts = self.outbox.retry(row.key, why, after=self.backoff(row.attempts + 1, after), now=self._clock())
        self.count("tp_proxy_retries_total", **labels)
        tripped = b.failed(why)
        if tripped:
            self._evidence("breaker", {"mapping": m.name, "state": "cooling", "why": why})
        if attempts >= int(self.retry["attempts"]):
            self.outbox.dead(row.key, f"gave up after {attempts} attempts: {why}")
            self.count("tp_proxy_dead_letters_total", mapping=m.name)
            self._note(logging.WARNING, "gave up: to the dead letters", key=row.key, attempts=attempts, why=why,
                       **labels)
            self._evidence("dead_letter", {"mapping": m.name, "key": row.key, "record_id": row.record_id,
                                           "why": f"gave up after {attempts} attempts: {why}"})
        else:
            self._note(logging.INFO, "will retry", key=row.key, attempts=attempts, why=why, cooling=tripped, **labels)

    # ── running ──────────────────────────────────────────────────────────────────────────────────────────────────

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        for name, p in list(self.sources.items()) + list(self.targets.items()):
            await p.start()
        if not self.dry_run and self.identity is not None:
            signed_in = False
            try:
                await self.identity.token()
                signed_in = True
            except IdentityError as e:
                if e.status == 403 and e.error_type in PARK_TYPES:
                    # V0683 83-PH: a suspended or revoked agent's proxy runs on: it reads its state at each report,
                    # anchors its evidence signed, and asks its machine to park where its owner chose that
                    self._read_refusal(e.status, e.error_type, "token")
                    self._note(logging.WARNING, "the registry holds this agent suspended or revoked: the proxy runs on "
                                                "and reads its state at each status report", why=e.detail)
                elif e.status is not None and 400 <= e.status < 500 and e.status != 429:
                    raise
                else:
                    self._note(logging.WARNING, "no token yet: the calls will retry", why=e.detail)
            if self.identity.mtls_dir:
                if signed_in:
                    await self._first_certificate()
                # without a certificate yet, the renewal asks each minute and enrolls once the registry issues one
                self._svid_task = self.identity.start_svid_renewal()
        if self.service_enabled:
            from .service import start_service
            self._service = await start_service(self, self.listen)
        self._started_at = self._clock()
        if self.report_every_s > 0 and not self.dry_run and self.client is not None:
            self._report_task = asyncio.ensure_future(self._report_loop())
        if self.anchors is not None and not self.dry_run and self.client is not None:
            self._anchor_task = asyncio.ensure_future(self._anchor_loop())
        if self.park_cfg is not None and not self.dry_run and self.client is not None:
            self._park_task = asyncio.ensure_future(self._park_loop())
        if self.prune_cfg is not None and not self.dry_run:
            self._prune_task = asyncio.ensure_future(self._prune_loop())
        if self.summarizers:
            self._summarize_task = asyncio.ensure_future(self._summarize_loop())
        if self.evidence_cfg is not None and not self.dry_run:
            # the spec this proxy runs, at every start (a changed spec is a restart)
            self._evidence("spec", {"name": self.spec.name, "sha256": getattr(self.spec, "sha256", None)})
            self._evidence_task = asyncio.ensure_future(self._evidence_loop())

    async def _first_certificate(self) -> None:
        """The agent's certificate at the start. A registry that cannot be reached, or cannot issue one just now, is no
        reason to stand still: the records are taken in, and the renewal asks again. A settled refusal ends the start."""
        from ..mtls import IronhandError, IronhandUnavailableError
        try:
            await self.identity.ensure_svid()
            return
        except IronhandUnavailableError as e:
            if not e.again:
                raise
            why = str(e)
        except IronhandError as e:
            if e.status_code != 429 and e.status_code < 500:
                raise
            why = str(e)
        except httpx.HTTPError as e:
            why = f"the registry could not be reached: {type(e).__name__}"
        self._note(logging.WARNING, "no certificate yet: the renewal asks again each minute", why=why)

    async def _run_source(self, name: str, src: Source) -> None:
        delay = 1.0
        while not self._stopping:
            try:
                async for rec in src.records():
                    if self._stopping:
                        return
                    await self.ingest(name, rec)
                    self._last_read[name] = self._clock()
                    if not self.dry_run:
                        await src.committed(rec)       # only once the row is on disk
                    delay = 1.0
                self.finished_sources.add(name)
                self._note(logging.INFO, "the source has no more records", source=name)
                self._wake.set()
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - a source that fails is started again, later each time
                self.count("tp_proxy_source_errors_total", source=name)
                self._note(logging.ERROR, "the source failed: starting it again", source=name,
                           why=f"{type(e).__name__}: {e}", after_s=delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, float(self.retry["max_s"]))

    async def _dispatch_loop(self) -> None:
        while not self._stopping:
            n = await self.dispatch_once()
            if n == 0:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self.poll_s)
                except asyncio.TimeoutError:
                    pass

    def _held(self) -> List[str]:
        """The mappings that send nothing now: paused by hand, or stopped by their breaker."""
        if self._work_held():
            # V0683 83-PH: no evidence, no dispatch: every row waits (the evidence's own too, which cannot be written)
            return list(self.mappings)
        return [name for name in self.mappings if self.paused(name) or not self.breakers[name].allows()]

    def _work_held(self) -> bool:
        return (self.evidence_down is not None and self.evidence_cfg is not None
                and self.evidence_cfg["hold_work"] and not self.dry_run)

    def machine_ready(self, *, max_age_s: float = 60.0, min_charge: Optional[float] = None) -> Tuple[bool, str]:
        """V0683 83-PB: whether the machine can take paid work now, and the reason when not (for the box's log and
        metrics only). Ready needs a running proxy, an agent its registry does not hold, no park required, the
        evidence writable where work waits on it, the proxy not paused, and a reading of the machine no older than
        max_age_s (by the proxy's clock) that says idle or working, with its charge at min_charge or above when one
        is set, and no fatal error where the spec maps one."""
        if self._stopped:
            return False, "the proxy is stopping"
        said = ((self.park["reading"] or {}).get("status") if self.park_cfg is not None else None)
        if said in ("suspended", "revoked") or (self.identity is not None and self.identity.last_error
                                                and getattr(self.identity, "last_error_type", None) in PARK_TYPES):
            return False, "the agent is held at its registry"
        if self.park_cfg is not None and self.park["required"]:
            return False, "a park is required"
        if self._work_held():
            return False, "the evidence cannot be written"
        if self.paused():
            return False, "the proxy is paused"
        reading = self.park["machine"] if self.park_cfg is not None else None
        if not reading or self._park_seen_at is None:
            return False, "no reading of the machine yet"
        age = self._clock() - self._park_seen_at
        if age > max_age_s:
            return False, f"the machine's last reading is {age:.0f} s old"
        if reading["state"] not in ("idle", "working"):
            return False, f"the machine reads {reading['state']}"
        if self._park_fault:
            return False, "the machine reports a fatal error"
        if min_charge is not None:
            charge = self._park_charge
            if charge is None:
                return False, "the machine reports no charge"
            if charge < min_charge:
                return False, f"the machine's charge {charge:g} is below {min_charge:g}"
        return True, ""

    # ── the evidence: what it records beside the deliveries, and whether it can be written (V0683 83-PH) ──────────

    def _evidence(self, kind: str, data: Mapping[str, Any]) -> None:
        """One line of the class `kind` for the evidence, when the spec records that class. Lines wait in order and the
        evidence loop writes them (evidence_flush); a class writes at most EVIDENCE_PER_MINUTE lines a minute."""
        cfg = self.evidence_cfg
        if cfg is None or kind not in cfg["record"] or self.dry_run:
            return
        now = self._clock()
        win = self._evidence_window.setdefault(kind, [now, 0, 0])
        if now - win[0] >= 60:
            win[0], win[1] = now, 0
        if win[1] >= EVIDENCE_PER_MINUTE:
            win[2] += 1
            self.count("tp_proxy_evidence_suppressed_total", kind=kind)
            return
        if len(self._evidence_queue) >= EVIDENCE_WAITING:
            self._evidence_lost += 1
            self.count("tp_proxy_evidence_lost_total", kind=kind)
            return
        win[1] += 1
        doc = {k: v for k, v in data.items() if v is not None}
        if win[2]:
            doc["suppressed_before"], win[2] = win[2], 0
        self._evidence_queue.append(Event(
            event_id=f"{kind}-{uuid.uuid4().hex[:16]}", event_type=f"proxy.{kind}",
            aggregate_id=self.identity.agent_did if self.identity is not None else "", data=doc,
            occurred_at=datetime.now(timezone.utc)))
        self._evidence_wake.set()

    async def evidence_flush(self) -> int:
        """Write the lines that wait, oldest first; at the first that cannot be written it stops (that line stays first)
        and the evidence is down. Answers how many were written."""
        sink = self.targets.get(self.evidence_cfg["sink"]) if self.evidence_cfg is not None else None
        n = 0
        record = getattr(sink, "record", None)
        if callable(record):
            # V0688 87-KS: every line that waits is in the folder here and under the signature first, whatever the mirror does,
            # so a stop loses none; a line already kept appends nothing when it is delivered after
            recorded = set()
            for ev in list(self._evidence_queue):
                try:
                    await record(ev, key=f"tpev-{ev.event_id}")
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 - a line that cannot be written holds the work, never the loop
                    self._evidence_failed(f"{type(e).__name__}: {e}")
                    return n
                recorded.add(id(ev))
            if getattr(sink, "may_lag", lambda: False)():
                # the mirror may lag: a line counts once it is here, and the copy is a separate, patient act
                while self._evidence_queue and id(self._evidence_queue[0]) in recorded:
                    ev = self._evidence_queue.popleft()
                    self.count("tp_proxy_evidence_lines_total", kind=ev.event_type.split(".", 1)[-1])
                    n += 1
                await self._mirror_catch_up(sink)
                return n
        while sink is not None and self._evidence_queue:
            ev = self._evidence_queue[0]
            try:
                await sink.deliver(ev, key=f"tpev-{ev.event_id}", dry_run=False)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - a line that cannot be written holds the work, never the loop
                self._evidence_failed(f"{type(e).__name__}: {e}")
                return n
            if self._evidence_queue and self._evidence_queue[0] is ev:      # not written by another flush meanwhile
                self._evidence_queue.popleft()
                self.count("tp_proxy_evidence_lines_total", kind=ev.event_type.split(".", 1)[-1])
                n += 1
        return n

    async def evidence_tick(self) -> None:
        """Ask the evidence sink whether a line can be written now (its folder, its room) and whether every line is signed
        (a key in a chip may be away for a while); write what waits; the evidence is up again only once all succeed."""
        if self.evidence_cfg is None or self.dry_run:
            return
        sink = self.targets.get(self.evidence_cfg["sink"])
        check, signed = getattr(sink, "writable", None), getattr(sink, "signed", None)
        try:
            why = check() if callable(check) else None
            if why is None and callable(signed):
                why = await signed()
        except Exception as e:  # noqa: BLE001 - a check that breaks is an evidence that cannot be shown writable
            why = f"{type(e).__name__}: {e}"
        if why is not None:
            self._evidence_failed(why)
            return
        await self.evidence_flush()          # (a mirror that may lag is caught up there, at every check)
        if not self._evidence_queue:
            self._evidence_ok()

    async def _mirror_catch_up(self, sink: Any) -> None:
        """V0688 87-KS: copy what a mirror that may lag still lacks. A copy that fails is the sink's to note (the status says how
        far behind the mirror is); it never holds the work, which looks at the folder here alone."""
        catch_up = getattr(sink, "catch_up", None)
        if not callable(catch_up):
            return
        before = (getattr(sink, "mirror_status", lambda: None)() or {}).get("down")
        try:
            await catch_up()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - a mirror that cannot be reached is not an evidence that cannot be written
            self._note(logging.WARNING, "the evidence mirror could not be brought up to date", why=f"{type(e).__name__}: {e}")
        after = (getattr(sink, "mirror_status", lambda: None)() or {}).get("down")
        if before is None and after is not None:
            self._note(logging.WARNING, "the evidence mirror is away: the lines are kept here and the work goes on", why=after["why"])
        elif before is not None and after is None:
            self._note(logging.WARNING, "the evidence mirror is back and has every line", since=before["since"])

    async def _evidence_loop(self) -> None:
        checked: Optional[float] = None
        while not self._stopping:
            self._evidence_wake.clear()
            try:
                if checked is None or self._clock() - checked >= self.evidence_probe_s[1 if self.evidence_down else 0]:
                    checked = self._clock()
                    await self.evidence_tick()
                elif self.evidence_down is None:
                    await self.evidence_flush()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the loop goes on; the next check decides
                self._note(logging.ERROR, "the evidence check failed", why=f"{type(e).__name__}: {e}")
            every = self.evidence_probe_s[1 if self.evidence_down else 0]
            try:
                await asyncio.wait_for(self._evidence_wake.wait(), timeout=max(0.05, checked + every - self._clock()))
            except asyncio.TimeoutError:
                pass

    def _evidence_failed(self, why: str) -> None:
        if self.evidence_cfg is None:
            return
        first = self.evidence_down is None
        self.evidence_down = {"why": why, "since": (self.evidence_down or {}).get("since") or _stamp(self._clock())}
        if first:
            self.count("tp_proxy_evidence_down_total")
            self._note(logging.ERROR, "the evidence cannot be written: no new work goes out until it can; the proxy "
                                      "goes on observing, and park requests still go"
                       if self.evidence_cfg["hold_work"] else "the evidence cannot be written", why=why)

    def _evidence_ok(self) -> None:
        if self.evidence_down is None:
            return
        since, self.evidence_down = self.evidence_down["since"], None
        self._note(logging.WARNING, "the evidence can be written again: work goes out again", since=since)
        self._wake.set()

    def _dispatch_refusal(self, m: MappingSpec) -> Optional[str]:
        """Why no work goes to this mapping's machine now, or None: the machine must report the certified model
        weights (its last report, from the source the mapping names). A reported hash is the machine's word."""
        d = m.dispatch or {}
        rep = d["reported"]
        got = self._reported.get((rep["source"], rep["path"]))
        if got is None:
            return f"the machine has reported no model weights yet ({rep['source']} {rep['path']}): no work goes to it"
        if got != d["weights_sha256"]:
            return (f"the machine reports model weights {got}, not the certified {d['weights_sha256']}: no work goes "
                    f"to it")
        return None

    def idle(self) -> bool:
        """Every source finished and nothing can be sent now (rows of a paused or stopped mapping wait for a resume,
        rows in their backoff for their time)."""
        if not set(self.sources) <= self.finished_sources:
            return False
        if self.paused():
            return True
        return not self.outbox.due(limit=1, now=self._clock(), skip_mappings=self._held())

    async def run(self, *, until_idle: bool = False, stop: Optional[asyncio.Event] = None) -> None:
        """Run until `stop` is set (or, with until_idle, until every source finished and nothing is due)."""
        await self.start()
        self._tasks = [asyncio.ensure_future(self._run_source(n, s)) for n, s in self.sources.items()]
        self._tasks.append(asyncio.ensure_future(self._dispatch_loop()))
        try:
            while True:
                if stop is not None and stop.is_set():
                    break
                if until_idle and self.idle():
                    break
                await asyncio.sleep(0.05)
        finally:
            await self.stop()

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._stopping = True
        for task in (self._report_task, self._anchor_task, self._park_task, self._prune_task, self._summarize_task,
                     self._evidence_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001 - a report that failed is not why a proxy stops
                    pass
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []
        if self._park_writes:
            # the park outcomes not yet in the evidence go in before the head is anchored
            try:
                await asyncio.wait_for(asyncio.gather(*list(self._park_writes), return_exceptions=True), timeout=STOP_WAIT_S)
            except (asyncio.CancelledError, Exception) as e:  # noqa: BLE001 - never keeps a proxy from stopping
                self._note(logging.WARNING, "the last park outcomes did not reach the evidence or its mirror in time",
                           why=type(e).__name__)
        self._park_writes_closed = True
        if self._evidence_task is not None:
            # V0683 83-PH: the lines that wait go in before the head is anchored (what cannot be written is counted)
            self._evidence_task = None
            try:
                await asyncio.wait_for(self.evidence_flush(), timeout=STOP_WAIT_S)
            except (asyncio.CancelledError, Exception) as e:  # noqa: BLE001 - never keeps a proxy from stopping
                self._note(logging.WARNING, "the evidence lines that waited were not written", why=f"{type(e).__name__}: {e}")
            if self._evidence_queue:
                self._note(logging.WARNING, "evidence lines not written at shutdown", lines=len(self._evidence_queue))
        if self._anchor_task is not None:
            # V0683 83-PH: the head as it stands now nothing more is written, anchored at shutdown
            self._anchor_task = None
            try:
                await asyncio.wait_for(self._send_anchor(), timeout=STOP_WAIT_S)
            except (asyncio.CancelledError, Exception) as e:  # noqa: BLE001 - an anchor never keeps a proxy from stopping
                self._note(logging.WARNING, "the anchor at shutdown was not sent", why=f"{type(e).__name__}: {e}")
        if self._svid_task is not None:
            self._svid_task.cancel()
            self._svid_task = None
        for name, p in list(self.sources.items()) + list(self.targets.items()):
            try:
                await p.stop()
            except Exception as e:  # noqa: BLE001
                self._note(logging.WARNING, "a plugin did not stop cleanly", plugin=name, why=str(e))
        if self._service is not None:
            await self._service.cleanup()
            self._service = None
        if self.client is not None:
            await self.client.aclose()
        self._started = False

    def close(self) -> None:
        self.outbox.close()
        if self._base is not None:
            self._base.close()

    # ── the status report (V0664, C2) ───────────────────────────────────────────────

    def report(self) -> Dict[str, Any]:
        """What a proxy tells its registry about itself: its name, the SDK's version, how long it has run, and for each
        mapping and source a few counts and flags. NAMES AND COUNTS ONLY: never a record, a config value, a secret, or the
        text of an error (a breaker is reported by the name of its state, never by its reason)."""
        from .. import __version__
        sw = self.outbox.switches()
        by = self.outbox.counts_by_mapping()
        now = self._clock()

        def breaker(name: str) -> Optional[str]:
            st = sw.get(f"breaker:{name}")
            return str(st.get("state")) if isinstance(st, dict) and st.get("state") else None

        def stamp(t: Optional[float]) -> Optional[str]:
            return (datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t is not None else None)
        return {
            "name": self.spec.name, "sdk_version": __version__,
            "uptime_s": int(max(0.0, now - self._started_at)) if self._started_at is not None else 0,
            "mappings": {m: {"pending": int(by.get(m, {}).get("pending", 0)), "done": int(by.get(m, {}).get("done", 0)),
                             "dead": int(by.get(m, {}).get("dead", 0)), "paused": bool(sw.get(f"pause:{m}")),
                             "breaker": breaker(m)} for m in self.mappings},
            "sources": {n: {"finished": n in self.finished_sources, "last_read_at": stamp(self._last_read.get(n))}
                        for n in self.sources},
            # V0683 83-PH: a registry that takes anchors takes V0683's report, so with anchors on it carries the clock
            **({"clock": {"offset_ms": self.clock["offset_ms"]}}
               if self.anchors is not None and self.clock is not None
               and abs(self.clock["offset_ms"]) <= ANCHOR_MAX_OFFSET_MS else {}),
            # V0683 83-PH: with the park loop on, the machine's state and the newest park request's outcome
            **self._park_fields(),
        }

    async def _post_report(self) -> None:
        assert self.client is not None
        problem = None
        try:
            r = await self.client.call("POST", "/api/v1/agents/me/proxy-status", json=self.report(),
                                       idempotency_key=f"tpstatus-{uuid.uuid4().hex}")
        except asyncio.CancelledError:
            raise
        except Refused as e:                  # the registry issues the agent no token: its type may be a reading
            self._registry_answered(e.status)
            self._read_refusal(e.status, e.answer.get("type") if isinstance(e.answer, Mapping) else None, "token")
            problem = type(e).__name__
        except Retry as e:
            self._registry_answered(e.status)
            problem = type(e).__name__
        except Exception as e:  # noqa: BLE001 - a status report never stops a proxy
            problem = type(e).__name__
        else:
            self._registry_answered(r.status_code)
            if r.status_code < 300:
                self._read_answer(r, "report")
            else:
                problem = f"HTTP {r.status_code}"
                self._read_refusal(r.status_code, problem_type(r), "report")
        if problem is None:
            self._report_warned_at = None
            return
        now = self._clock()
        if self._report_warned_at is None or now - self._report_warned_at >= 3600:
            self._report_warned_at = now
            self._note(logging.WARNING, f"the status report was not taken ({problem}); it is tried again every "
                                        f"{int(self.report_every_s)} s and said again here after an hour")

    async def _report_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while not self._stopping:
            self._report_now.clear()
            began = loop.time()
            await self._post_report()
            try:
                await asyncio.wait_for(self._report_now.wait(), timeout=self.report_every_s)
            except asyncio.TimeoutError:
                continue
            # asked for at once (V0683 83-PH: a signed park event): still no sooner than the floor after the last one
            rest = self.report_floor_s - (loop.time() - began)
            if rest > 0:
                await asyncio.sleep(rest)

    # ── the clock and the evidence anchors (V0683 83-PH) ──────────────────────────────────────────────────

    def _on_clock(self, sample: Dict[str, Any]) -> None:
        """A measurement of the registry's clock (at a token): kept, and the control lane's offset follows it while it
        is within clock_max_offset_ms (beyond, no instruction made on the registry's clock can be judged)."""
        was = self.clock_ok()
        self.clock = dict(sample)
        off = sample.get("offset_ms")
        ok = isinstance(off, int) and abs(off) <= self.clock_max_offset_ms
        self.clock_offset_ms = float(off) if ok else None
        if not ok and was is not False:
            self._note(logging.WARNING, "the proxy's clock is off the registry's by more than the limit: /health says "
                                        "degraded and the control lane judges no instruction made on the registry's clock",
                       offset_ms=off, max_offset_ms=self.clock_max_offset_ms)

    def clock_ok(self) -> Optional[bool]:
        """None before the first measurement; whether the last one is within clock_max_offset_ms."""
        if self.clock is None:
            return None
        off = self.clock.get("offset_ms")
        return isinstance(off, int) and abs(off) <= self.clock_max_offset_ms

    def prune_once(self) -> int:
        """V0683 83-PH: delete the done rows older than the spec's age; answers how many (counted, noted when any)."""
        assert self.prune_cfg is not None
        n = self.outbox.prune_done(self.prune_cfg["after_s"], now=self._clock())
        self.prune_state = {"last_at": _stamp(self._clock()), "pruned": int(self.prune_state["pruned"]) + n}
        if n:
            self.count("tp_proxy_outbox_pruned_total", float(n))
            self._note(logging.INFO, "outbox: done rows pruned", rows=n, older_than_s=self.prune_cfg["after_s"])
        return n

    async def _prune_loop(self) -> None:
        while not self._stopping:
            try:
                self.prune_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - a prune that fails is tried again later; it never stops a proxy
                self._note(logging.WARNING, "the outbox prune failed", why=f"{type(e).__name__}: {e}")
            await asyncio.sleep(self.prune_cfg["every_s"])

    async def _anchor_loop(self) -> None:
        assert self.anchors is not None
        while not self._stopping:
            try:
                await self._send_anchor()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - an anchor never stops a proxy
                self._note(logging.WARNING, "the evidence anchor failed", why=f"{type(e).__name__}: {e}")
            await asyncio.sleep(self.anchors["every_s"])

    async def _send_anchor(self) -> Optional[Dict[str, Any]]:
        """Send the evidence chain's head to the registry: in the status report while the agent holds a token; signed on
        the token-less route while the registry issues it none or refuses its report (a suspended or revoked agent).
        Returns what was recorded in anchor_state['last'], or None when there was nothing new to anchor."""
        cfg = self.anchors
        sink = self.targets.get(cfg["sink"]) if cfg else None
        if sink is None or self.client is None or self.dry_run:
            return None
        off = (self.clock or {}).get("offset_ms")
        fields = self._park_fields()
        anchor = await sink.anchor(offset_ms=off if isinstance(off, int) and abs(off) <= ANCHOR_MAX_OFFSET_MS else None,
                                   machine=fields.get("machine"), park=fields.get("park"))
        if anchor is None or anchor["seq"] == self.anchor_state.get("taken_seq"):
            return None                       # nothing written yet, or nothing since the anchor the registry took
        try:
            r = await self.client.call("POST", "/api/v1/agents/me/proxy-status", json={**self.report(), "anchor": anchor},
                                       idempotency_key=f"tpanchor-{uuid.uuid4().hex}")
        except Refused as e:                  # the registry issues the agent no token
            self._registry_answered(e.status)
            self._read_refusal(e.status, e.answer.get("type") if isinstance(e.answer, Mapping) else None, "token")
            return await self._send_signed_anchor(anchor, f"no token: {e.detail}")
        except Retry as e:
            self._registry_answered(e.status)
            return self._anchored(anchor, "report", False, f"not sent: {e.detail}")
        self._registry_answered(r.status_code)
        if r.status_code in (401, 403):       # the registry refuses the agent's report
            self._read_refusal(r.status_code, problem_type(r), "report")
            return await self._send_signed_anchor(anchor, f"the report was refused (HTTP {r.status_code})")
        if r.status_code >= 300:
            return self._anchored(anchor, "report", False, f"the report was not taken (HTTP {r.status_code})")
        body = self._read_answer(r, "report")
        ans = body.get("anchor") if isinstance(body.get("anchor"), dict) else {}
        if not ans:
            return self._anchored(anchor, "report", False, "the registry's answer names no anchor (a registry before "
                                                           "V0683 does not take them)")
        too_old = ("the evidence is signed with a P-256 key, which a registry takes from V0688 on: this one is older, and "
                   "takes Ed25519 only") if ans.get("why") == "malformed" and "alg" in anchor else None
        return self._anchored(anchor, "report", bool(ans.get("taken")), None if ans.get("taken") else ans.get("why"),
                              pinned=ans.get("pinned"), because=too_old)

    async def _send_signed_anchor(self, anchor: Dict[str, Any], why: str) -> Dict[str, Any]:
        assert self.client is not None
        try:
            r = await self.client.anonymous("POST", "/api/v1/evidence-anchors", json=anchor)
        except Retry as e:
            self._registry_answered(e.status)
            return self._anchored(anchor, "signed", False, f"not sent: {e.detail}")
        self._registry_answered(r.status_code)
        if r.status_code == 200:
            self._read_answer(r, "signed")
            return self._anchored(anchor, "signed", True, None, because=why)
        word = {401: "not_verified", 429: "rate", 413: "too_large"}.get(r.status_code, f"HTTP {r.status_code}")
        if r.status_code in (404, 409):
            try:
                body = r.json()
            except ValueError:
                body = None
            code = body.get("code") if isinstance(body, dict) else None
            word = _SIGNED_CODES.get(code, word) if isinstance(code, str) else word
        return self._anchored(anchor, "signed", False, word, because=why)

    def _anchored(self, anchor: Dict[str, Any], via: str, taken: bool, why: Optional[str], *,
                  pinned: Optional[str] = None, because: Optional[str] = None) -> Dict[str, Any]:
        last = {"seq": anchor["seq"], "key_id": anchor["key_id"], "via": via, "taken": taken, "why": why,
                "at": datetime.fromtimestamp(self._clock(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if pinned:
            last["pinned"] = pinned
        if because:
            last["because"] = because
        self.anchor_state["last"] = last
        if taken:
            self.anchor_state["taken_seq"] = anchor["seq"]
        outcome = "taken" if taken else (why if why in ANCHOR_REFUSALS else "not_taken")
        self.count("tp_proxy_anchors_total", via=via, outcome=outcome)
        self._note(logging.INFO if taken else logging.WARNING,
                   "evidence anchor taken" if taken else "evidence anchor not taken", **last)
        return last

    # ── the park loop (V0683 83-PH) ──────────────────────────────────────────────────────────────────────────────
    #
    # Safe-park is a request, not a state, and it is level-triggered. Whether park is required comes from the registry's
    # current answers, the newest winning: the status report's answer (its state), a refusal the registry typed
    # agent_suspended or agent_revoked (at the report or the token route), a signed anchor's answer, and the signed
    # agent.safe_park_requested event, which counts until a state reading newer than it says otherwise. Any other refusal,
    # and no answer, say nothing (could not verify): the newest reading stands. While park is required and the machine
    # does not read parked, a fresh park request goes on the control lane: when park becomes required, at each reconnect
    # (the broker's control lane, the registry after it could not be reached, or the machine back from offline on the same
    # order; one reconnect seen twice within PARK_COALESCE_S of a request the lane took makes one request), when the
    # machine starts moving under an order, and every repeat_s; after the controller declined, only at a reconnect or an order's start. When park is no
    # longer required nothing is sent: no resume. The request is advisory; the machine's controller decides how it comes
    # to rest, and its emergency stop is never involved.

    def _park_fields(self) -> Dict[str, Any]:
        """What the status report and a signed anchor carry: the machine's state, the newest request's outcome. V0685
        85-PH: while the machine's last reading carries a fatal error, the machine's part says so (fault: true, never the
        error itself), so its registry reads it as not available; the field is left out while there is none, so a
        registry that predates it takes the report it always took."""
        if self.park_cfg is None:
            return {}
        out: Dict[str, Any] = {}
        if self.park["machine"]:
            out["machine"] = dict(self.park["machine"])
            if self._park_fault:
                out["machine"]["fault"] = True
        last = self.park["last"]
        if last:
            out["park"] = {"outcome": last["outcome"], "at": last["at"]}
        return out

    def _read_answer(self, r: Any, via: str) -> Dict[str, Any]:
        """A registry answer's JSON object ({} when it is not one); the state it names is kept and read."""
        try:
            body = r.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return {}
        if isinstance(body.get("state"), dict):
            self.registry_state = {"via": via, "state": body["state"], "at": self._clock()}
            self._read_state(body["state"], via)
        return body

    def _read_state(self, st: Mapping[str, Any], via: str) -> None:
        if isinstance(st.get("safe_park"), str):
            self.park["choice"] = st["safe_park"]
        park = st.get("park") if isinstance(st.get("park"), Mapping) else {}
        req = park.get("required")
        if isinstance(req, bool):
            reasons = [str(x.get("class")) for x in (park.get("reasons") or []) if isinstance(x, Mapping)]
            self._park_reading(via, req, status=str(st.get("status") or ""), reasons=reasons)

    def _read_refusal(self, status: Optional[int], kind: Optional[str], via: str) -> bool:
        """A 403 the registry typed agent_suspended or agent_revoked is a reading: park is required, unless the newest
        state answer named the owner's choice as freeze only. A refusal of any other type says nothing. True when it was
        such a reading."""
        if status != 403 or kind not in PARK_TYPES:
            return False
        self._park_reading(via, self.park["choice"] != "freeze_only",
                           status="revoked" if kind.endswith("/agent_revoked") else "suspended")
        return True

    def _park_reading(self, via: str, required: bool, *, at: Optional[float] = None, slack: float = 0.0,
                      **extra: Any) -> None:
        """A reading of whether park is required. The newest wins: one older than the reading held (an event delivered
        late) changes nothing. `slack`: a time named to the whole second counts against a reading made in that second."""
        if self.park_cfg is None:
            return
        at = self._clock() if at is None else at
        self.count("tp_proxy_park_readings_total", via=via, required="true" if required else "false")
        if self._park_read_at is None or at + slack >= self._park_read_at:
            was = self.park["required"]
            self._park_read_at = max(at, self._park_read_at or at)
            self.park["required"] = required
            said = {k: v for k, v in extra.items() if v not in (None, "", [])}
            self.park["reading"] = {"via": via, "required": required, "at": _stamp(at), **said}
            if required and was is not True:
                self._note(logging.WARNING, "park is required: the park loop asks the machine's controller to come to "
                                            "rest", via=via, **said)
                # a new episode: an earlier episode's request is history, and an answer to it changes nothing now
                self.park["last"] = None
                self._park_sent = None
                self._park_poke("required")
            elif not required and was is True:
                self._note(logging.INFO, "park is no longer required: no resume is sent; the machine stays at rest until "
                                         "new work is released", via=via)

    def _registry_answered(self, status: Optional[int]) -> None:
        """Whether the registry could be reached: no answer, a 5xx or a 429 say it could not; any other answer says it
        could, and the first one after it could not is a reconnect, at which the park loop asks again."""
        if status is None or status >= 500 or status == 429:
            self._registry_down = True
        elif self._registry_down:
            self._registry_down = False
            if self.park_cfg is not None:
                self._park_poke("registry")

    def _park_poke(self, why: str) -> None:
        """Wake the park loop now: park became required, a reconnect, an order's start. Each is also when a decline
        stops holding the loop back."""
        self.park["declined"] = False
        self._park_why = why
        self._park_wake.set()

    def _park_reconnected(self) -> None:
        self._park_poke("reconnect")

    def _park_observe(self, source: str, rec: Record) -> None:
        """A record the park loop reads: the machine's state (park.machine.source), or the registry's signed event (a
        theprotocol_events source). It never stops a source: a record it cannot read is counted and noted."""
        try:
            if source == self.park_cfg["machine"]["source"]:
                self._park_machine(rec)
            ps = self.spec.sources.get(source)
            if ps is not None and ps.type in TP_SOURCES:
                self._park_event(rec)
        except Exception as e:  # noqa: BLE001
            self._note(logging.WARNING, "the park loop could not read a record", source=source,
                       why=f"{type(e).__name__}: {e}")

    def _park_machine(self, rec: Record) -> None:
        m = self.park_cfg["machine"]
        try:
            if not takes(m.get("when"), rec):
                return
            got = apply({k: m[k] for k in PARK_MACHINE_NODES if k in m}, rec)
        except (Refused, ValueError, TypeError) as e:
            self.count("tp_proxy_park_machine_total", result="unread")
            self._note(logging.WARNING, "the machine's state is not in this record", record_id=rec.record_id,
                       why=getattr(e, "detail", None) or str(e))
            return
        state = got.get("state")
        if state not in MACHINE_STATES:
            self.count("tp_proxy_park_machine_total", result="unread")
            self._note(logging.WARNING, "the machine's state is not a word the park loop knows", record_id=rec.record_id,
                       state=str(state)[:40], known=", ".join(MACHINE_STATES))
            return
        at = _when(got.get("read_at"))
        if at is None:
            at = rec.observed_at.timestamp() if rec.observed_at else self._clock()
        before = (self.park["machine"] or {}).get("state")
        self.park["machine"] = {"state": state, "read_at": _stamp(at)}
        charge = got.get("charge")
        if isinstance(charge, (int, float)) and not isinstance(charge, bool):
            # V0683 83-PB: the battery's share, when mapped; kept on the box (the registry's report takes state,
            # read_at and whether a fatal error holds the machine, never the charge), read by machine_ready
            self._park_charge = float(charge)
        elif "charge" in m:
            self._park_charge = None
        if "fault" in m:
            # V0683 83-PB: a fatal error the machine reports, when mapped (a non-empty list, or true): a vehicle that
            # stopped on a drive fault still reads idle, so the fault holds paid work by itself (machine_ready); a
            # reading without one clears it. V0685 85-PH: the status report says so too (_park_fields)
            self._park_fault = bool(got.get("fault"))
        self._park_seen_at = self._clock()                         # when the proxy read it (its own clock)
        self.count("tp_proxy_park_machine_total", result="read")
        order = got.get("order")
        changed = "order" in m and order != self._park_order
        # an order's start: the machine goes to work, or takes another order while working (never the first reading);
        # back from offline on the same order it is the machine's link returning: a reconnect
        if state == "working" and before is not None and (before != "working" or changed):
            self._park_poke("reconnect" if before == "offline" and not changed else "order")
        if "order" in m and not (state == "offline" and order is None):
            self._park_order = order                      # an offline reading names no order: the last one known stands
        if state == "parked":
            self._park_outcome("parked", at=at)
        elif got.get("answer") in ("acknowledged", "declined"):
            last = self.park["last"] or {}
            if last.get("id") and ("answer_for" not in m or got.get("answer_for") == last["id"]):
                self._park_outcome(got["answer"], at=at, rid=last["id"])

    def _park_event(self, rec: Record) -> None:
        """agent.safe_park_requested, signed (its source checked the HMAC): park is required as of the event's time,
        unless a state reading newer than that says otherwise; and the state is read at once."""
        meta = rec.meta or {}
        if meta.get("event_type") != PARK_EVENT:
            return
        data = rec.payload if isinstance(rec.payload, Mapping) else {}
        did = self.identity.agent_did if self.identity is not None else None
        if not did or data.get("agent_did") != did:
            return
        at = _when(data.get("requested_at"))
        if at is None:
            at = _when(meta.get("occurred_at"))
        if at is not None and self.clock_offset_ms is not None:
            at -= self.clock_offset_ms / 1000.0          # the registry's clock, to the proxy's
        # the registry names the time to its whole second: the event counts against a reading made in that second
        self._park_reading("webhook", True, at=at, slack=1.0, reason=str(data.get("reason") or "") or None)
        self._report_now.set()

    async def _park_loop(self) -> None:
        # the first pass covers what was asked before the loop ran; a poke that comes during a pass, or as the repeat
        # timer runs out, is never lost: it is read after every wait, and its reason is the pass's
        why = "start"
        self._park_wake.clear()
        self._park_why = None
        while not self._stopping:
            try:
                await self._park_pass(why)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the park loop never stops a proxy
                self._note(logging.WARNING, "the park loop failed a pass", why=f"{type(e).__name__}: {e}")
            try:
                await asyncio.wait_for(self._park_wake.wait(), timeout=self.park_repeat_s)
            except asyncio.TimeoutError:
                pass
            if self._park_wake.is_set():
                self._park_wake.clear()
                why, self._park_why = (self._park_why or "poke"), None
            else:
                why = "repeat"

    async def _park_pass(self, why: str) -> None:
        if self.park["required"] is not True:
            return
        if (self.park["machine"] or {}).get("state") == "parked":
            return                                        # the parked predicate holds
        if self.park["declined"] and why == "repeat":
            return                                        # the controller said no: only at a reconnect or an order start
        sink = self.targets.get(self.park_cfg["sink"])
        up = getattr(sink, "control_connected", None)
        if callable(up) and not up():
            if why != "start":
                self._park_outcome("unreachable", at=self._clock(), why="the control lane is not connected")
            return                                        # its reconnect asks again, with a fresh request
        last = self.park["last"] or {}
        if (why == "reconnect" and self._park_sent is not None and self._park_sent_at is not None
                and self._clock() - self._park_sent_at < PARK_COALESCE_S
                and not (last.get("id") == self._park_sent and last.get("outcome") in ("unreachable", "declined"))):
            # one reconnect seen twice (the lane's and the machine's link back): the request just made answers both
            self.count("tp_proxy_park_coalesced_total")
            return
        rid = f"tp-park-{uuid.uuid4().hex[:12]}"
        inst = self._park_instruction(rid)
        self._park_sent, self._park_sent_at = rid, self._clock()
        self.park["requests"] += 1
        self.count("tp_proxy_park_requests_total", reason=why)
        try:
            await sink.control(inst)
        except Exception as e:  # noqa: BLE001 - a lane that fails is an unreachable machine, never a stopped loop
            self._park_outcome("unreachable", at=self._clock(), rid=rid, why=f"{type(e).__name__}: {e}")

    def _park_instruction(self, rid: str) -> Dict[str, Any]:
        """The park request: the spec's topic, vars and payload (its text {park_id} the request's own id), made now on
        the lane's own clock (a park request is never one the registry made), with the spec's age limit."""
        inst = {"topic": self.park_cfg["topic"], "vars": dict(self.park_cfg.get("vars") or {}),
                "payload": _fill(self.park_cfg["payload"], rid), "made_at": int(time.time() * 1000), "clock": "local",
                "source": f"park:{rid}", "park": True}
        if self.park_cfg.get("max_age_ms"):
            inst["max_age_ms"] = int(self.park_cfg["max_age_ms"])
        return inst

    def _park_lane(self, rid: str, outcome: str, detail: Any) -> None:
        """What the control lane did with a park request."""
        if outcome == "published":
            self._park_outcome("requested", at=self._clock(), rid=rid)
        elif outcome in ("refused", "failed", "dropped_offline", "dropped_stale", "dropped_unjudgeable"):
            self._park_outcome("unreachable", at=self._clock(), rid=rid, why=str(detail or outcome))

    def _park_outcome(self, outcome: str, *, at: float, rid: Optional[str] = None, why: Optional[str] = None) -> None:
        """The newest park request's outcome: requested, acknowledged, declined, unreachable, parked. An outcome for a
        request older than the newest changes nothing, and parked ends a request. Each change is counted, noted and
        written to the evidence."""
        last = self.park["last"]
        if rid is not None and rid != self._park_sent:
            return
        if outcome == "parked" and last is None:
            return                                        # parked with no request made: the machine's state says it
        rid = rid if rid is not None else (last or {}).get("id")
        if last is not None and last.get("id") == rid and last["outcome"] in (outcome, "parked"):
            return
        self.park["last"] = {"id": rid, "outcome": outcome, "at": _stamp(at)}
        if outcome == "declined":
            self.park["declined"] = True
        self.count("tp_proxy_park_outcomes_total", outcome=outcome)
        self._note(logging.INFO if outcome in ("requested", "acknowledged", "parked") else logging.WARNING,
                   f"park request: {outcome}", request=rid, why=why)
        name = self.park_cfg.get("evidence") or (self.anchors or {}).get("sink")
        sink = self.targets.get(name) if name else None
        if sink is None or self.dry_run or self._park_writes_closed:
            return
        reading = self.park["reading"] or {}
        ev = Event(event_id=f"park-{uuid.uuid4().hex[:16]}", event_type="proxy.park_request",
                   aggregate_id=self.identity.agent_did if self.identity is not None else "",
                   data={"outcome": outcome, "at": _stamp(at), "request_id": rid, "why": why,
                         "required_by": reading.get("via"),
                         "machine": dict(self.park["machine"]) if self.park["machine"] else None},
                   occurred_at=datetime.now(timezone.utc))
        task = asyncio.ensure_future(self._park_write(sink, ev))
        self._park_writes.add(task)
        task.add_done_callback(self._park_writes.discard)

    async def _park_write(self, sink: Any, ev: Event) -> None:
        try:
            await sink.deliver(ev, key=f"tppark-{ev.event_id}", dry_run=False)
        except Exception as e:  # noqa: BLE001 - a line that cannot be written is noted, never a stopped loop
            self._note(logging.WARNING, "a park outcome was not written to the evidence", why=f"{type(e).__name__}: {e}")
            if self.evidence_cfg is not None and sink is self.targets.get(self.evidence_cfg["sink"]):
                self._evidence_failed(f"{type(e).__name__}: {e}")

    # ── what status, health and metrics read ─────────────────────────────────────────────────────────────────────

    def status(self) -> Dict[str, Any]:
        sw = self.outbox.switches()
        by = self.outbox.counts_by_mapping()
        return {
            "name": self.spec.name, "agent_did": self.identity.agent_did if self.identity else None,
            "registry": self.spec.registry or None,
            "dry_run": self.dry_run, "paused": bool(sw.get("pause")),
            "outbox": self.outbox.counts(),
            "mappings": {
                m: {**by.get(m, {"pending": 0, "done": 0, "dead": 0}),
                    "paused": bool(sw.get(f"pause:{m}")), "breaker": sw.get(f"breaker:{m}")}
                for m in self.mappings},
            "identity": ({"tokens_issued": self.identity.issued, "last_error": self.identity.last_error,
                          # V0683 83-PH: the registry holds the agent suspended or revoked (its typed refusal), or None
                          "held": next((k.rsplit("/agent_", 1)[-1] for k in PARK_TYPES
                                        if self.identity.last_error and getattr(self.identity, "last_error_type", None) == k), None),
                          "mtls": bool(self.identity.mtls_dir), "svid": bool(self.identity.client_cert()),
                          "own_key": self.identity.own_key, "sign_in": self.identity.sign_in}
                         if self.identity is not None else None),
            # V0683 83-PH
            "clock": ({"offset_ms": self.clock["offset_ms"], "rtt_ms": self.clock.get("rtt_ms"),
                       "measured_at": datetime.fromtimestamp(self.clock["measured_at"], timezone.utc).strftime(
                           "%Y-%m-%dT%H:%M:%SZ"),
                       "max_offset_ms": self.clock_max_offset_ms, "ok": bool(self.clock_ok())}
                      if self.clock is not None else None),
            "anchors": ({**self.anchors, "last": self.anchor_state["last"]} if self.anchors is not None else None),
            "park": ({"required": self.park["required"], "reading": self.park["reading"], "choice": self.park["choice"],
                      "machine": self.park["machine"], "charge": self._park_charge, "fault": self._park_fault,
                      "last": self.park["last"],
                      "declined": self.park["declined"],
                      "requests": self.park["requests"], "sink": self.park_cfg["sink"], "topic": self.park_cfg["topic"],
                      "repeat_s": self.park_repeat_s}
                     if self.park_cfg is not None else None),
            "outbox_prune": ({**self.prune_cfg, **self.prune_state} if self.prune_cfg is not None else None),
            "summarize": {name: sm.status() for name, sm in self.summarizers.items()} or None,
            # V0683 83-PH: what the evidence records, and whether it can be written (while not, no new work goes out)
            "evidence": ({"sink": self.evidence_cfg["sink"], "record": list(self.evidence_cfg["record"]),
                          "hold_work": self.evidence_cfg["hold_work"], "down": self.evidence_down,
                          "waiting": len(self._evidence_queue), "lost": self._evidence_lost,
                          "mirror": getattr(self.targets.get(self.evidence_cfg["sink"]), "mirror_status", lambda: None)()}
                         if self.evidence_cfg is not None else None),
        }
