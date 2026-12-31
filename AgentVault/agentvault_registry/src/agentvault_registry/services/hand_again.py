"""90-HA: hand in again after a failed test.

When the agreed test fails on the delivery that stands, the worker may hand in again until the work's date, without being
asked. One value says it: `again_until`, on the order's row and on the contract part's row. The two writers of a verdict
set it (services/acceptance.py); a new delivery sets it to now. "Open" is `again_until > now()`, and everybody reads only
that. The delivery that stands stays on its row, with its number (`delivery_no`); the ones it replaced are kept in
`work_deliveries`. An accept, release or reject names the delivery it means (missing means 1).

The work's date is an order's `deadline`; a part's `due_at`, else the contract's `deadline`; without any it is 7 days
after the verdict. Not for: a tolerance or quantum test (one opening, one verdict), an order with an automatic test
(`eval_bounty://`) and an order the code rail still owns.

The setting WORK_DELIVERIES_MAX (default 10) is the number of deliveries a part may have; 1 is as before this.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from typing import Any, Dict, List, Mapping, Optional

from sqlalchemy import text

DEFAULT_MAX = 10
DEFAULT_DAYS = 7
NOTHING_CHANGED = "Nothing in it changed since the test failed."
# the row holds no round of changes that is open (services/work_steps): the payer's date stands over the test's
NOT_ASKED = "NOT (COALESCE(again_by, '') = 'payer' AND COALESCE(again_until, now()) > now())"


def max_deliveries() -> int:
    """WORK_DELIVERIES_MAX: at most this many deliveries of one part; 1 means one delivery, as before."""
    try:
        return max(1, int(str(os.getenv("WORK_DELIVERIES_MAX", DEFAULT_MAX)).strip()))
    except ValueError:
        return DEFAULT_MAX


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(v: Any) -> Optional[dt.datetime]:
    if isinstance(v, str):
        try:
            v = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(v, dt.datetime):
        return None
    return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def is_open(again_until: Any, now: Optional[dt.datetime] = None) -> bool:
    until = _aware(again_until)
    return until is not None and until > (now or _now())


def left_by(again_by: Any) -> str:
    """Who left the time that runs: the payer, asking for changes, or a failed test (V0691 91-CH)."""
    return "payer" if again_by == "payer" else "test"


def offer(again_until: Any, delivery_no: Any, again_by: Any) -> Optional[Dict[str, Any]]:
    """`hand_in_again` as an answer says it: until when, the number the next delivery takes, and `by` who left the time
    ("payer" or "test"); None when not open, or when the delivery that stands is the last one the setting allows."""
    if not is_open(again_until) or int(delivery_no or 1) >= max_deliveries():
        return None
    return {"until": _aware(again_until).isoformat(), "number": int(delivery_no or 1) + 1, "by": left_by(again_by)}


def said_until(again_until: Any) -> Optional[str]:
    """Until when, as a line says it, while it is still ahead; else None (a value that cannot be read says nothing)."""
    if not is_open(again_until):
        return None
    return _aware(again_until).astimezone(dt.timezone.utc).strftime("%d %b %H:%M UTC")


def named(number: Optional[int]) -> int:
    """The delivery an accept, release or reject means: missing means the first."""
    return 1 if number is None else int(number)


def other_delivery_sentence(standing: int, came: Any) -> str:
    """Why an act naming another delivery than the one that stands is refused."""
    at = _aware(came)
    if at is None:
        return f"Delivery {standing} stands. Look at it first."
    when = at.astimezone(dt.timezone.utc)
    stamp = when.strftime("%H:%M UTC") if when.date() == _now().date() else when.strftime("%d %b %H:%M UTC")
    return f"A newer delivery came at {stamp}. Look at it first. It is delivery {standing}."


def _content(deliverable: Any) -> str:
    return json.dumps(deliverable if deliverable is not None else {}, sort_keys=True, separators=(",", ":"), default=str)


def same_content(one: Any, other: Any) -> bool:
    return _content(one) == _content(other)


class Refused(Exception):
    """A hand-in that changes nothing and is answered 409 with `sentence`."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def judge(*, standing_no: int, standing: Any, offered: Any, number: Optional[int], again_until: Any, closed: str,
          asked: bool = False) -> str:
    """What a hand-in on work that already has a delivery is: "done" (the same one again: answered as done, nothing is
    written) or "new" (it becomes delivery standing_no + 1). Anything else raises Refused; `closed` is the rail's own
    sentence for work that takes no further delivery. `asked`: a round of changes the payer asked for is open and the test has
    said nothing but "passed" on the delivery that stands, so the same content as the next number is a new delivery
    (V0691 91-CH: what lies behind a link may have changed)."""
    nxt = standing_no + 1
    if same_content(standing, offered):
        if number is None or number == standing_no:
            return "done"
        if number == nxt:
            if not asked:
                raise Refused(NOTHING_CHANGED)
        else:
            raise Refused(f"Delivery {standing_no} stands.")
    if number is not None and number != nxt:
        raise Refused(f"Delivery {standing_no} stands. Another one is number {nxt}.")
    if not is_open(again_until) or standing_no >= max_deliveries():
        raise Refused(closed)
    return "new"


def _digest(deliverable: Any) -> str:
    return "sha256:" + hashlib.sha256(_content(deliverable).encode("utf-8")).hexdigest()


async def keep_earlier(db, rail: str, work: str, part: int, number: int, came: Any, deliverable: Any) -> None:
    """The delivery that is about to be replaced, kept under its number; in the caller's transaction."""
    await db.execute(text(
        "INSERT INTO work_deliveries (rail, work, part, number, submitted_at, content, digest) "
        "VALUES (:r, :w, :p, :n, :t, CAST(:c AS JSONB), :d) ON CONFLICT (rail, work, part, number) DO NOTHING"),
        {"r": rail, "w": work, "p": int(part or 0), "n": int(number), "t": _aware(came),
         "c": None if deliverable is None else _content(deliverable), "d": None if deliverable is None else _digest(deliverable)})


async def refuse_an_earlier_one(db, rail: str, work: str, part: int, deliverable: Any) -> None:
    """A verdict binds to the content, so the content of an earlier delivery the test has not passed gets no new one:
    refused. Without a verdict on it (no test, or a round of changes before the test spoke) it may come again."""
    same = [one for one in await earlier(db, rail, work, int(part or 0)) if same_content(one["deliverable"], deliverable)]
    if same and await not_passed(db, rail, work, part, deliverable):
        raise Refused(f"That is delivery {same[0]['number']} again, and the test has had its say on it.")


async def not_passed(db, rail: str, work: str, part: int, deliverable: Any) -> bool:
    """The test has said something other than "passed" on this content."""
    from . import acceptance
    _agreement, verdicts = await acceptance.recorded(db, rail, work, int(part or 0) or None)
    holder = {"deliverable": deliverable} if rail == "guild_work_order" else {"_milestone": {"deliverable": deliverable}}
    digest = acceptance.delivery_digest(rail, holder)
    said = [(v.get("verdict") or {}).get("outcome") for v in verdicts if (v.get("verdict") or {}).get("delivery_digest") == digest]
    return any(outcome != "passed" for outcome in said)


async def earlier(db, rail: str, work: str, part: Optional[int] = None) -> List[Dict[str, Any]]:
    """The deliveries a newer one replaced, oldest first; read by whoever reads the delivery that stands."""
    rows = (await db.execute(text(
        "SELECT part, number, submitted_at, content, digest FROM work_deliveries WHERE rail = :r AND work = :w "
        "AND (CAST(:p AS INTEGER) IS NULL OR part = :p) ORDER BY part, number"), {"r": rail, "w": work, "p": part})).mappings().all()
    out = []
    for row in rows:
        content = row["content"]
        if isinstance(content, str):
            content = json.loads(content)
        came = _aware(row["submitted_at"])
        out.append({"part": int(row["part"]), "number": int(row["number"]), "submitted_at": came.isoformat() if came else None,
                    "deliverable": content, "digest": row["digest"]})
    return out


def work_date(rail: str, row: Mapping[str, Any]) -> Optional[dt.datetime]:
    """The date the work has to be done by: an order's deadline, a part's due_at, else the contract's deadline."""
    if rail == "guild_work_order":
        return _aware(row.get("deadline"))
    return _aware((row.get("_milestone") or {}).get("due_at")) or _aware(row.get("deadline"))


async def _not_for(db, rail: str, ref: str, seq: Optional[int], row: Mapping[str, Any], kind: str) -> bool:
    if kind == "tolerance":
        return True
    if rail == "guild_work_order":
        from agentvault_registry.routers.guild import _parse_eval_bounty
        from .code_changes import SWEEP_OWNED_STATES
        if _parse_eval_bounty(row.get("spec") or ""):
            return True
        owned = (await db.execute(text("SELECT state FROM code_changes WHERE order_id = :o"), {"o": ref})).scalars().all()
        if any(state in SWEEP_OWNED_STATES for state in owned):
            return True
        quantum = await db.execute(text(
            "SELECT 1 FROM guild_order_events WHERE order_id = :r AND event_type = 'quantum_test_agreed' LIMIT 1"), {"r": ref})
    else:
        quantum = await db.execute(text(
            "SELECT 1 FROM contract_events WHERE contract_id = :r AND event_type = 'quantum_test_agreed' "
            "AND payload->>'milestone' = :s LIMIT 1"), {"r": ref, "s": str(seq)})
    return quantum.first() is not None


async def open_after_failed_test(db, rail: str, ref: str, seq: Optional[int], row: Mapping[str, Any], kind: str) -> Optional[dt.datetime]:
    """Called by the writers of a verdict when the delivery that stands failed: sets `again_until` to the work's date,
    in the caller's transaction, and returns it; None where no further delivery is taken. `row` is
    services/acceptance.work_row's (the order, or the contract with its part under `_milestone`), read under its lock."""
    standing = row if rail == "guild_work_order" else (row.get("_milestone") or {})
    if standing.get("status") != "submitted" or int(standing.get("delivery_no") or 1) >= max_deliveries():
        return None
    if await _not_for(db, rail, ref, seq, row, kind):
        return None
    until = work_date(rail, row) or (_now() + dt.timedelta(days=DEFAULT_DAYS))
    if until <= _now():
        return None
    if rail == "guild_work_order":
        await db.execute(text("UPDATE guild_work_orders SET again_until = :u, again_by = 'test' WHERE id = :o AND status = 'submitted' "
                              "AND " + NOT_ASKED), {"u": until, "o": ref})
        # an order shown among the contracts has its one part there, which says the same
        await db.execute(text(
            "UPDATE contract_milestones SET again_until = :u, again_by = 'test' WHERE seq = 1 AND status = 'submitted' AND contract_id = "
            "(SELECT contract_id FROM guild_work_orders WHERE id = :o) AND " + NOT_ASKED), {"u": until, "o": ref})
    else:
        await db.execute(text(
            "UPDATE contract_milestones SET again_until = :u, again_by = 'test' WHERE contract_id = :c AND seq = :s "
            "AND status = 'submitted' AND " + NOT_ASKED), {"u": until, "c": ref, "s": seq})
    return until
