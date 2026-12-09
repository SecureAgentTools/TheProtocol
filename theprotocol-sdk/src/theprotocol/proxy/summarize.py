"""Fast data stays on the box: a mapping's summarizer and its ring (V0683 83-PH).

A mapping from a high-rate source (a vehicle's state at 1-50 Hz, a sensor's readings) may name `summarize`; its records
then never reach the outbox one by one. Each raw message goes to the ring, a table of the proxy's own file bounded in
rows and age (oldest dropped first, each drop counted), and the summarizer hands the mapping one record per window:

    summarize:
      window_s: 60                          # one summary a minute (and/or `change`)
      fields:                               # what a summary tracks: first and last, the least and the most of numbers
        node: $.payload.vda5050.state.last_node
        charge: $.payload.vda5050.state.charge
      change: {node: 0, charge: 5}          # a summary at once when a field changes (a number by more than its deadband)
      ring: {rows: 100000, age_s: 86400}    # the defaults

The record the mapping maps is {payload: {summary: {from, to, count, first, last, min, max, root, why[, changed][,
window_s]}}}: `from` and `to` the first and last message's time, `why` window, change or full (the window reached half
the ring's rows, so its messages are all still there when it closes), `root` the RFC 6962 Merkle root over the window's
messages, each leaf {"sha256": the SHA-256 of the message's canonical JSON}, as theprotocol.registry.audit_evidence
builds roots. The ring keeps each message with its hash, so `tp-proxy ring` proves a window against its root, or one
message against it without the others. A window's messages are its rows after the last closed one; a restart rebuilds
the open window from the ring and does not summarize a window twice (the summary's record id names its first and last
row, and the newest summary in the outbox says where the closed ones end).
"""
from __future__ import annotations

import hashlib
import json
import numbers
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .mapping import _MISSING, lookup
from .outbox import Outbox
from .plugins import Record

RING_ROWS = 100_000
RING_AGE_S = 86_400
SUMMARY_PREFIX = "summary:"


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def leaf(sha256: str) -> Dict[str, str]:
    return {"sha256": sha256}


def root_of(hashes: List[str]) -> str:
    """The RFC 6962 root over the window's message hashes (theprotocol.registry.audit_evidence.merkle_root)."""
    from ..registry.audit_evidence import merkle_root
    return merkle_root([leaf(h) for h in hashes])


def _number(v: Any) -> bool:
    return isinstance(v, numbers.Real) and not isinstance(v, bool)


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class Window:
    start: float
    first_id: int = 0
    last_id: int = 0
    first_at: float = 0.0
    last_at: float = 0.0
    count: int = 0
    first: Dict[str, Any] = field(default_factory=dict)
    last: Dict[str, Any] = field(default_factory=dict)
    low: Dict[str, Any] = field(default_factory=dict)
    high: Dict[str, Any] = field(default_factory=dict)
    hashes: List[str] = field(default_factory=list)


def config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """A mapping's `summarize` with its defaults."""
    window_s = float(cfg["window_s"]) if cfg.get("window_s") is not None else None
    ring = cfg.get("ring") or {}
    rows = int(ring.get("rows", RING_ROWS))
    age_s = float(ring.get("age_s", max(RING_AGE_S, 2 * (window_s or 0))))
    return {"window_s": window_s, "fields": dict(cfg["fields"]), "change": dict(cfg.get("change") or {}),
            "rows": rows, "age_s": age_s, "full": max(1, rows // 2)}


def problems(cfg: Dict[str, Any]) -> List[str]:
    """What the spec check refuses in a mapping's `summarize` (the schema has the shapes)."""
    out: List[str] = []
    if cfg.get("window_s") is None and not cfg.get("change"):
        out.append("summarize: a window (window_s) or a change filter (change), or both")
    for name in cfg.get("change") or {}:
        if name not in (cfg.get("fields") or {}):
            out.append(f"summarize.change.{name}: not one of summarize.fields")
    c = config(cfg)
    if c["window_s"] is not None and c["age_s"] < 2 * c["window_s"]:
        out.append("summarize.ring.age_s: at least twice window_s, so a closed window's messages are still on the box")
    return out


class Summarizer:
    """One summarized mapping: its open window, its ring, the values its last summary said."""

    def __init__(self, mapping: str, source: str, cfg: Dict[str, Any], outbox: Outbox):
        self.mapping, self.source, self.outbox = mapping, source, outbox
        self.cfg = config(cfg)
        self.scope = f"summarize:{mapping}"
        self.dropped = 0
        self.summaries = 0
        self.closed_id = int(outbox.state_get(self.scope, "closed_id", 0) or 0)
        newest = outbox._x("SELECT record_id FROM outbox WHERE mapping = ? AND record_id LIKE ? ORDER BY created_at DESC, "
                           "rowid DESC LIMIT 1", (mapping, SUMMARY_PREFIX + "%")).fetchone()
        if newest is not None:
            # a summary in the outbox whose closing mark never reached the state (a stop in between)
            try:
                self.closed_id = max(self.closed_id, int(str(newest[0]).rsplit("-", 1)[1]))
            except (IndexError, ValueError):
                pass
        self.sent: Dict[str, Any] = dict(outbox.state_get(self.scope, "sent", {}) or {})
        self.rows = outbox.ring_count(mapping)
        self.open: Optional[Window] = None
        for r in outbox.ring_rows(mapping, after_id=self.closed_id):
            self._take(json.loads(r["raw"]), r["at"], r["sha256"], r["id"])

    # ── taking a message ──────────────────────────────────────────────────

    def add(self, doc: Dict[str, Any], at: float) -> List[Record]:
        """Keep one raw message (the record as the mapping would see it) and answer the summaries it closes: the window
        before it when its time is up, then its own when a change field moved past its deadband or the window is full."""
        out: List[Record] = []
        if self.due(at):
            out.append(self.close("window"))
        raw = canonical(doc)
        sha = hashlib.sha256(raw).hexdigest()
        over = max(0, self.rows + 1 - self.cfg["rows"])
        rid, dropped = self.outbox.ring_put(self.mapping, at, sha, raw.decode("utf-8"), drop_oldest=over)
        self.rows += 1 - dropped
        self.dropped += dropped
        changed = self._take(doc, at, sha, rid)
        if changed:
            out.append(self.close("change", changed))
        elif self.open is not None and self.open.count >= self.cfg["full"]:
            out.append(self.close("full"))
        return out

    def _take(self, doc: Dict[str, Any], at: float, sha: str, rid: int) -> List[str]:
        w = self.open
        if w is None:
            w = self.open = Window(start=at, first_id=rid, first_at=at)
        w.count += 1
        w.last_id, w.last_at = rid, at
        w.hashes.append(sha)
        changed = []
        for name, path in self.cfg["fields"].items():
            v = lookup(doc, path)
            if v is _MISSING:
                continue
            w.first.setdefault(name, v)
            w.last[name] = v
            if _number(v):
                if not _number(w.low.get(name)) or v < w.low[name]:
                    w.low[name] = v
                if not _number(w.high.get(name)) or v > w.high[name]:
                    w.high[name] = v
            if name in self.cfg["change"]:
                if name not in self.sent:
                    changed.append(name)
                else:
                    was = self.sent[name]
                    band = self.cfg["change"][name]
                    if _number(v) and _number(was):
                        if abs(v - was) > band:
                            changed.append(name)
                    elif v != was:
                        changed.append(name)
        return changed

    # ── closing a window ──────────────────────────────────────────────────

    def due(self, now: float) -> bool:
        return (self.open is not None and self.cfg["window_s"] is not None
                and now >= self.open.start + self.cfg["window_s"])

    def close(self, why: str, changed: Optional[List[str]] = None) -> Record:
        w = self.open
        assert w is not None
        summary: Dict[str, Any] = {"from": _iso(w.first_at), "to": _iso(w.last_at), "count": w.count, "first": w.first,
                                   "last": w.last, "min": w.low, "max": w.high, "root": root_of(w.hashes), "why": why}
        if changed:
            summary["changed"] = changed
        if self.cfg["window_s"] is not None:
            summary["window_s"] = self.cfg["window_s"]
        rec = Record(record_id=f"{SUMMARY_PREFIX}{w.first_id}-{w.last_id}", payload={"summary": summary},
                     source=self.source, observed_at=datetime.fromtimestamp(w.last_at, timezone.utc),
                     meta={"summarized": self.mapping})
        for name in self.cfg["change"]:
            if name in w.last:
                self.sent[name] = w.last[name]
        self.open = None
        self.closed_id = w.last_id
        self.summaries += 1
        return rec

    def closed(self) -> None:
        """The summary is in the outbox: remember where the closed windows end (after, so a stop between the two is
        read back from the outbox at the next start)."""
        self.outbox.state_set(self.scope, "closed_id", self.closed_id)
        self.outbox.state_set(self.scope, "sent", self.sent)

    def tick(self, now: float) -> List[Record]:
        """Close the window when its time is up; drop the ring's messages older than its age."""
        out = [self.close("window")] if self.due(now) else []
        trimmed = self.outbox.ring_trim_age(self.mapping, now - self.cfg["age_s"])
        self.rows -= trimmed
        self.dropped += trimmed
        return out

    def status(self) -> Dict[str, Any]:
        w = self.open
        return {"window_s": self.cfg["window_s"], "open": None if w is None else {"since": _iso(w.first_at), "count": w.count},
                "summaries": self.summaries, "ring": {"rows": self.rows, "max_rows": self.cfg["rows"],
                                                      "max_age_s": self.cfg["age_s"], "dropped": self.dropped}}


def prove(outbox: Outbox, mapping: str, record_id: str) -> Dict[str, Any]:
    """A summary's window read back from the ring: its messages' hashes and the root they make. `holds` when every
    message of the window is still on the box and each still hashes to its leaf."""
    try:
        a, b = (int(x) for x in record_id[len(SUMMARY_PREFIX):].split("-", 1))
    except ValueError:
        return {"holds": False, "problems": [f"{record_id!r} is not a summary's record id"]}
    rows = outbox.ring_rows(mapping, after_id=a - 1, upto_id=b)
    problems_: List[str] = []
    for r in rows:
        if hashlib.sha256(r["raw"].encode("utf-8")).hexdigest() != r["sha256"]:
            problems_.append(f"ring row {r['id']}: the message no longer hashes to its leaf")
    if not rows or rows[0]["id"] != a or rows[-1]["id"] != b:
        problems_.append("the window's first or last message is no longer in the ring (its age or rows cap)")
    return {"mapping": mapping, "record_id": record_id, "count": len(rows), "root": root_of([r["sha256"] for r in rows]),
            "leaves": [r["sha256"] for r in rows], "holds": not problems_, "problems": problems_}
