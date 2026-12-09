"""V0683 83-SW: one way to write a finding into the inbox (forensic_findings), for every scanner, and its states.

A finding is open until a person acts on it: acked (seen, looking), resolved (dealt with) or dismissed (not a problem).
When its scanner sees it again:
  * acked and dismissed stay as they are unless the finding grew (its count is larger than when last seen): then it is
    open again, because the person decided about less than there is now;
  * resolved stays resolved for what the person resolved: a pattern finding seen again on payments all made after the
    resolution (its first counted payment is later) is a new occurrence and opens again, as does a count finding
    that grew;
  * open stays open.
upsert() answers the status before and after, and whether the admins were already told of this finding (alerted_at),
so a scanner tells them once when a high finding opens (mark_alerted).
"""
from __future__ import annotations

import datetime as _dt
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import text

STATES = ("open", "acked", "resolved", "dismissed")
# the states a person may set; open again included (a mistake undone)
SETTABLE = STATES

# the status before the write is read in its own statement, under the row's lock: a read inside the writing statement
# does not see the row that statement changes
_BEFORE = text("SELECT status FROM forensic_findings WHERE finding_key = :k FOR UPDATE")

_UPSERT = text("""
  INSERT INTO forensic_findings
    (finding_key, source, severity, title, detail, count, amount, currency, frame, last_seen,
     detector, detector_version, window_seconds, first_payment_at, subject, evidence)
  VALUES (:k, :src, :sev, :t, :d, :n, :amt, :cur, :fr, now(), :det, :ver, :win, :fpa, :subj, CAST(:ev AS jsonb))
  ON CONFLICT (finding_key) DO UPDATE SET
    last_seen = now(), count = excluded.count, severity = excluded.severity, detail = excluded.detail,
    title = excluded.title, amount = excluded.amount,
    detector = coalesce(excluded.detector, forensic_findings.detector),
    detector_version = coalesce(excluded.detector_version, forensic_findings.detector_version),
    window_seconds = coalesce(excluded.window_seconds, forensic_findings.window_seconds),
    first_payment_at = coalesce(excluded.first_payment_at, forensic_findings.first_payment_at),
    subject = coalesce(excluded.subject, forensic_findings.subject),
    evidence = coalesce(excluded.evidence, forensic_findings.evidence),
    status = CASE
      WHEN forensic_findings.status IN ('acked', 'dismissed')
           AND coalesce(excluded.count, 0) <= coalesce(forensic_findings.count, 0)
        THEN forensic_findings.status
      WHEN forensic_findings.status = 'resolved'
           AND coalesce(excluded.count, 0) <= coalesce(forensic_findings.count, 0)
           AND (excluded.first_payment_at IS NULL OR forensic_findings.resolved_at IS NULL
                OR excluded.first_payment_at <= forensic_findings.resolved_at)
        THEN 'resolved'
      ELSE 'open' END
  RETURNING status, alerted_at, (xmax = 0) AS inserted
""")


@dataclass(frozen=True)
class Written:
    status: str
    was: Optional[str]
    alerted_at: Optional[_dt.datetime]

    @property
    def opened(self) -> bool:
        """It is open now and was not just before (new, or opened again)."""
        return self.status == "open" and self.was != "open"


async def upsert(db, *, key: str, source: str, severity: str, title: str, detail: Optional[str],
                 count: Optional[int], amount: Optional[Any] = None, currency: Optional[str] = None,
                 frame: Optional[str] = None, detector: Optional[str] = None, detector_version: Optional[int] = None,
                 window_seconds: Optional[int] = None, first_payment_at: Optional[_dt.datetime] = None,
                 subject: Optional[str] = None, evidence: Optional[Dict[str, Any]] = None) -> Written:
    """Write one finding (see the module docstring); the caller commits."""
    before = (await db.execute(_BEFORE, {"k": key})).first()
    row = (await db.execute(_UPSERT, {
        "k": key, "src": source, "sev": severity, "t": title, "d": detail, "n": count,
        "amt": None if amount is None else (amount if isinstance(amount, (int, float, Decimal)) else Decimal(str(amount))),
        "cur": currency, "fr": frame, "det": detector, "ver": detector_version, "win": window_seconds,
        "fpa": first_payment_at, "subj": subject,
        "ev": None if evidence is None else json.dumps(evidence, default=str)})).first()
    # no row before, yet the write updated one: another writer inserted it in between, and an inserted finding is open
    was = before[0] if before is not None else (None if row[2] else "open")
    return Written(status=row[0], was=was, alerted_at=row[1])


async def mark_alerted(db, key: str) -> None:
    await db.execute(text("UPDATE forensic_findings SET alerted_at = now() WHERE finding_key = :k"), {"k": key})


async def set_state(db, key: str, state: str, actor: str, note: Optional[str]) -> Optional[Dict[str, Any]]:
    """A person's decision on a finding: its new state, who and when, and their note (kept when none is given).
    None when no finding has that key; the caller commits."""
    if state not in SETTABLE:
        raise ValueError(f"state must be one of {', '.join(SETTABLE)}")
    row = (await db.execute(text("""
        UPDATE forensic_findings SET
          status = :s,
          acked_at = CASE WHEN :s = 'acked' THEN now() ELSE acked_at END,
          acked_by = CASE WHEN :s = 'acked' THEN :a ELSE acked_by END,
          resolved_at = CASE WHEN :s IN ('resolved', 'dismissed') THEN now() WHEN :s = 'open' THEN NULL
                             ELSE resolved_at END,
          resolved_by = CASE WHEN :s IN ('resolved', 'dismissed') THEN :a WHEN :s = 'open' THEN NULL
                             ELSE resolved_by END,
          note = coalesce(:n, note)
        WHERE finding_key = :k
        RETURNING finding_key, status, acked_at, acked_by, resolved_at, resolved_by, note
    """), {"s": state, "a": actor, "n": (note or None), "k": key})).mappings().first()
    if row is None:
        return None
    out = dict(row)
    for k in ("acked_at", "resolved_at"):
        if out.get(k) is not None:
            out[k] = out[k].isoformat()
    return out
