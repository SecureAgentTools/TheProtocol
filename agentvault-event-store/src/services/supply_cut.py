"""V0671 71-A4 (order gwo_5848ab50ecf93e628c475c9a; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md revision 2 point 1 and section 3, "the cut"):
the store's settled sequence number and the supply recomputed at it. TPSA-2's store half; the auditor signs, this store only answers.

THE SETTLED SEQ. `seq` is drawn from a sequence at INSERT, and a sequence is not transactional: a writer can draw 10, another draw 11 and
commit first, and a reader that sees 11 has not yet seen 10 (71-M1 measured the replicator's exposure: 0 skips ever, a risk by structure).
So a cut never takes the highest seq it can see. It reads the highest value the sequence has HANDED OUT (N), then waits until every
transaction that was open at that moment has ended: a transaction that drew a value at or below N started before N was read, holds its
virtual transaction id until it ends, and so is in that set (the wait CREATE INDEX CONCURRENTLY uses). After the wait no row with seq <= N
can still appear: N is settled. The wait is only sound while the sequence hands out one value at a time (cache 1, as on every store
measured 2026-11-21); a store whose sequence caches more is refused, never answered.

THE FOLD AT N. The supply terms and the balances by account recomputed from the ledger alone, with the projection trigger's own arithmetic
(migrations/materialized_balances.sql, its LedgerBalanceChanged branch): each entry adds delta_liquid and delta_staked to its account (system
accounts keyed per emitting TEG: `<did>@<frame>`); each event's net goes to tokens_issued when its kind is mint or dispute_comp, to
tokens_destroyed (absolute) when slash or burn, else to transit_net. Only LedgerBalanceChanged is folded, which is the whole projection while
`projection_config.single_writer` is true (it is on EU and ASIA; a store still projecting the legacy typed events is refused). The fold is
additive, so `since` gives the part over since < seq <= N, and a reader holding a verified cut at `since` adds it (TPSA-2's chain: bounded
cost without a snapshot, which this store's projection never reads and EU and ASIA have never written).

Switch: SUPPLY_CUT_ENABLED (default false): off, the two routes answer 404 and nothing here runs.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

SEQUENCE = "events_seq_seq"
FOLDED_TYPE = "LedgerBalanceChanged"
ISSUED_KINDS = ("mint", "dispute_comp")
DESTROYED_KINDS = ("slash", "burn")
MAX_WAIT_S = 30.0


class CutRefusal(Exception):
    def __init__(self, status: int, code: str, sentence: str, **extra: Any) -> None:
        super().__init__(sentence)
        self.status, self.code, self.sentence, self.extra = status, code, sentence, extra


def enabled() -> bool:
    return (os.getenv("SUPPLY_CUT_ENABLED", "false") or "false").strip().lower() in ("1", "true", "yes", "on")


def _statement_timeout_ms() -> int:
    try:
        return max(1000, min(600000, int(os.getenv("SUPPLY_CUT_STATEMENT_TIMEOUT_MS", "60000"))))
    except ValueError:
        return 60000


async def _one(db: Any, sql: str, params: Optional[Dict[str, Any]] = None) -> Any:
    """One statement in its own short transaction, so a waiting cut never holds a transaction another cut would wait for."""
    row = (await db.execute(text(sql), params or {})).first()
    await db.commit()
    return row


async def handed_out(db: Any, sequence: str = SEQUENCE) -> int:
    """The highest value the sequence has handed out to anyone (non-transactional), refused unless it hands out one at a time."""
    row = await _one(db, "SELECT s.seqcache FROM pg_sequence s WHERE s.seqrelid = to_regclass(:name)", {"name": sequence})
    if row is None:
        raise CutRefusal(409, "no_sequence", f"this store has no {sequence}: nothing to settle")
    if int(row[0]) != 1:
        raise CutRefusal(409, "sequence_cache", f"{sequence} hands out {int(row[0])} values per session at a time: a settled seq cannot be "
                         "proved (a session may still hold values below one read now)")
    # the name is a code constant (never a request's), and to_regclass has just proved it names a sequence
    row = await _one(db, f"SELECT last_value, is_called FROM {sequence}")
    return int(row[0]) if row[1] else int(row[0]) - 1


async def _open_transactions(db: Any) -> List[str]:
    """The virtual transaction ids open now in this database, other than this session's, and its prepared transactions' ids."""
    rows = (await db.execute(text(
        "SELECT l.virtualxid FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
        "WHERE l.locktype = 'virtualxid' AND l.granted AND l.pid <> pg_backend_pid() AND a.datname = current_database()"))).all()
    prepared = (await db.execute(text("SELECT 'p:' || gid FROM pg_prepared_xacts WHERE database = current_database()"))).all()
    await db.commit()
    return sorted({str(r[0]) for r in rows if r[0]} | {str(r[0]) for r in prepared})


async def _still_open(db: Any, ids: List[str]) -> int:
    vx = [i for i in ids if not i.startswith("p:")]
    gids = [i[2:] for i in ids if i.startswith("p:")]
    row = await _one(db,
                     "SELECT (SELECT count(*) FROM pg_locks WHERE locktype = 'virtualxid' AND granted AND virtualxid = ANY(:vx))"
                     " + (SELECT count(*) FROM pg_prepared_xacts WHERE database = current_database() AND gid = ANY(:gids))",
                     {"vx": vx, "gids": gids})
    return int(row[0])


async def settled_seqs(db: Any, sequences: Sequence[str], timeout_s: float = 10.0, poll_s: float = 0.05) -> Dict[str, Any]:
    """For each named sequence, the highest N such that every transaction that drew a value at or below N has ended.

    One wait serves them all: every sequence is read first, then the transactions open at that moment are waited for, so a transaction that drew from
    any of them below its N started before that N was read and is in the set. CutRefusal(503) if one stays open past timeout_s."""
    timeout_s = max(0.0, min(float(timeout_s), MAX_WAIT_S))
    started = time.monotonic()
    handed = {name: await handed_out(db, name) for name in sequences}
    ids = await _open_transactions(db)
    waiting = len(ids)
    first = next(iter(handed.values()), 0)
    while ids:
        left = await _still_open(db, ids)
        if left == 0:
            break
        if time.monotonic() - started >= timeout_s:
            raise CutRefusal(503, "unsettled", f"{left} of the {waiting} transactions open when seq {first} was read had not ended after "
                             f"{timeout_s:g} s: seq {first} is not settled yet, retry", seq=first, still_open=left)
        await asyncio.sleep(poll_s)
    return {"settled": handed, "waited_for": waiting, "waited_ms": int((time.monotonic() - started) * 1000)}


async def settled_seq(db: Any, timeout_s: float = 10.0, poll_s: float = 0.05) -> Dict[str, Any]:
    """The highest N such that every transaction that drew a seq at or below N has ended; CutRefusal(503) if one stays open past timeout_s."""
    got = await settled_seqs(db, [SEQUENCE], timeout_s=timeout_s, poll_s=poll_s)
    return {"settled_seq": got["settled"][SEQUENCE], "waited_for": got["waited_for"], "waited_ms": got["waited_ms"]}


def _dec(v: Any) -> Decimal:
    return Decimal(str(v if v is not None else 0))


def _plain(d: Decimal) -> str:
    """A decimal as the projection's NUMERIC(36, 18) prints it: 18 places, no exponent (the canonical form TPSA-2 hashes)."""
    return f"{d.quantize(Decimal('1e-18')):f}"


def balances_root(balances: List[Dict[str, str]]) -> str:
    """sha256 over one line per account, sorted by account: `<account>\\t<liquid>\\t<staked>\\n`, amounts in the 18-place form."""
    h = hashlib.sha256()
    for b in sorted(balances, key=lambda x: x["account"]):
        h.update(f"{b['account']}\t{b['liquid']}\t{b['staked']}\n".encode("utf-8"))
    return h.hexdigest()


_LEGS = f"""
WITH ev AS (SELECT seq, data FROM events WHERE event_type = '{FOLDED_TYPE}' AND seq > :since AND seq <= :n),
legs AS (
  SELECT ev.seq, COALESCE(ev.data->>'kind', 'unknown') AS kind,
         CASE WHEN left(x->>'agent_did', 11) = 'teg:system:' OR left(x->>'agent_did', 27) = 'did:theprotocol:teg_system_'
              THEN (x->>'agent_did') || '@' || COALESCE(NULLIF(ev.data->>'frame', ''), 'unknown-frame')
              ELSE x->>'agent_did' END AS account,
         COALESCE((x->>'delta_liquid')::numeric, 0) AS dl, COALESCE((x->>'delta_staked')::numeric, 0) AS ds
  FROM ev, jsonb_array_elements(COALESCE(ev.data->'entries', '[]'::jsonb)) x
  WHERE x->>'agent_did' IS NOT NULL),
per AS (SELECT seq, kind, SUM(dl + ds) AS net FROM legs GROUP BY seq, kind)
"""


async def supply_at(db: Any, n: int, *, since: int = 0, with_balances: bool = False, settle_timeout_s: float = 10.0) -> Dict[str, Any]:
    """The supply terms (and the balances by account) folded from the ledger over since < seq <= n, n settled first."""
    if since < 0 or n < since:
        raise CutRefusal(422, "range", "since and seq are whole numbers with since <= seq")
    row = await _one(db, "SELECT single_writer FROM projection_config WHERE id = 1")
    if row is None or not row[0]:
        raise CutRefusal(409, "not_single_writer", "this store still projects the legacy typed events (projection_config.single_writer is not "
                         f"true): a fold of {FOLDED_TYPE} alone is not its projection")
    settled = await settled_seq(db, timeout_s=settle_timeout_s)
    if n > settled["settled_seq"]:
        raise CutRefusal(409, "not_settled", f"seq {n} is above the settled seq {settled['settled_seq']}", settled_seq=settled["settled_seq"])
    await db.execute(text(f"SET LOCAL statement_timeout = {_statement_timeout_ms()}"))
    terms = (await db.execute(text(_LEGS + """
SELECT
  (SELECT count(*) FROM per) AS events,
  COALESCE(SUM(CASE WHEN kind IN ('mint', 'dispute_comp') THEN net ELSE 0 END), 0) AS issued,
  COALESCE(SUM(CASE WHEN kind IN ('slash', 'burn') THEN abs(net) ELSE 0 END), 0) AS destroyed,
  COALESCE(SUM(CASE WHEN kind IN ('mint', 'dispute_comp', 'slash', 'burn') THEN 0 ELSE net END), 0) AS transit,
  (SELECT COALESCE(SUM(dl + ds), 0) FROM legs) AS circulating
FROM per"""), {"since": since, "n": n})).first()
    balances = [{"account": r[0], "liquid": _plain(_dec(r[1])), "staked": _plain(_dec(r[2]))}
                for r in (await db.execute(text(_LEGS + "SELECT account, SUM(dl), SUM(ds) FROM legs GROUP BY account"),
                                           {"since": since, "n": n})).all()]
    await db.commit()
    issued, destroyed, transit, circ = _dec(terms.issued), _dec(terms.destroyed), _dec(terms.transit), _dec(terms.circulating)
    net = issued - destroyed + transit
    out = {
        "method": "tpsa2-ledger-fold-v1",
        "folded_type": FOLDED_TYPE,
        "since_seq": since,
        "as_of_event_seq": n,
        "settled_seq": settled["settled_seq"],
        "events_folded": int(terms.events),
        "tokens_issued": _plain(issued),
        "tokens_destroyed": _plain(destroyed),
        "transit_net": _plain(transit),
        "net_supply": _plain(net),
        "total_circulating": _plain(circ),
        "delta": _plain(abs(net - circ)),
        "accounts": len(balances),
        "balances_root": balances_root(balances),
    }
    if with_balances:
        out["balances"] = sorted(balances, key=lambda x: x["account"])
    return out
