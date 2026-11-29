"""V0677 77-R3 (order gwo_9721f09ddf363895fc13df9b; DESIGN_2026-11-25_INHOUSE_WORK.md, part R3): one replay of the past trust edges from the
order books, so the trust graph holds what the rule in force (services/guild_reputation.fold_mode) would have folded.

Before V0677 every settled Guild order folded its trust edge (poster to payee, guild_reputation.fold_work_reputation) whoever the two sides were,
and a worker's home folded every travel credential it received. TRUST_FOLD_MODE=on folds only work for others from then on; this replay makes
the edges already written agree. `local_trust_scores` is one row per pair with no order reference, so what the Guild put into a row is read back
from the books:

  an order               its latest `verified` event's stars and its bounty, folded poster to payee (the worker when no firm is paid), exactly as
                         the edge writer adds them (guild_reputation.contribution). An order with no verified event (a dispute split, the
                         reaper's re-drive of a stuck settle) never folded and is not read; nor is a verified event without stars.
    in the row now?      its own log says: the last of its `verified` event (no note: settled before the rule or under off, so folded; under on
                         the note says folded or held), `trust_unfolded` and `trust_refolded` (this replay's own events).
  a travel credential    its stored stars and bounty, folded poster to the payee its signed claim names when that agent is homed here, else to
                         the worker, as the receive path does.
    in the row now?      unless its `trust_fold` (migration 0287) says held.
  should it be?          guild_reputation.scored: under off every one; under on an order whose recorded relation is unrelated, a credential
                         whose host signed unrelated into it.

For each row where a source's state and the rule disagree the replay takes the residual (the row less every contribution the books say it holds:
a transfer's or a dispute's signal, an evaluation, anything that is not this work) and writes the residual plus the contributions the rule keeps:
  - a row that held only Guild work becomes exactly what folding the kept work afresh writes (local_trust from the latest kept rating), and a
    row left with nothing is deleted;
  - a row that also holds other evidence keeps that evidence whole in its counts and its volume. Its local_trust is what a fresh computation in
    time order would end on, where the row's own value says which writer came last (_mixed_local_trust: the Guild's rating, or the other
    writers' satisfactory - unsatisfactory, services/local_trust_updater.py); where it cannot be told, the counts formula, and the plan names
    the row (`order_unknown`), since the order of the two writers' writes is in no book;
  - a row holding LESS than the books say (a residual below zero in a count or in the volume: a fold that never landed, a volume rounded by the
    integer column before migration 0171, a row someone changed) is not touched and is reported as short: the books and the row disagree, and
    nothing is guessed.
Each source it changes gets a mark (an order, a `trust_unfolded` or `trust_refolded` event on its own log, actor `trust_replay`; a credential, its
`trust_fold`), so a second run finds nothing to do. Contracts are not read: before V0677 a contract's fold was committed only when a later write
on the same session committed it (services/contract_settlement._on_completed), so no book says which contracts' folds are in the rows; the plan
counts them, apart, for the person who reads it.

WHAT IT MUST NEVER DO (the design's list and the order's): move a unit (no TEG call, no escrow, no ledger event: this module imports no money
path and writes only local_trust_scores, guild_order_events and guild_travel_credentials); refuse or hide work (it changes only what feeds
trust, every order and credential stays as it is and shown as before); change a version 1 receipt's digest (a receipt reads the latest verified
event's stars, which nothing here writes); guess (a row the books cannot explain is reported, never changed).

  plan(db)                      read-only: what the replay would write, each changed row's whole before-state (the backup), and its digest
  apply(db, expect=, run=)      re-plans under the rows' locks and applies only that same plan (another digest: ReplayRefused, nothing written);
                                the caller commits
  verify(db)                    read-only: the rows equal the books under the rule in force (ok), or everything does but the short rows the
                                replay leaves alone, each named (settled)
  rollback(db, plan, applied)   every row and mark of one apply put back (a row changed since is left alone and named); the caller commits
scratchpad/deps/r3_replay/r3_replay.py runs them on a frame, on a card, sandbox first.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text

from . import guild_reputation as gr

logger = logging.getLogger(__name__)

VERSION = "trust_replay/1"
ACTOR = "trust_replay"
UNFOLD, REFOLD = "trust_unfolded", "trust_refolded"
LOCK_KEY = 770300                     # pg_advisory_xact_lock: one replay (or its rollback) at a time on a registry
_ZERO = Decimal(0)


class ReplayRefused(Exception):
    """apply or rollback was asked to write a plan the books and the rows no longer match: nothing was written."""


@dataclass(frozen=True)
class Source:
    kind: str                         # order | credential
    ref: str
    frm: str
    to: str
    c: gr.Contribution
    at: str                           # when it folded: the order's settled_at, the credential's received_at (iso)
    folded: bool                      # the books: its contribution is in the row now
    should: bool                      # the rule in force: it feeds trust
    relation: Optional[str]

    @property
    def action(self) -> Optional[str]:
        return None if self.folded == self.should else ("refold" if self.should else "unfold")

    def detail(self) -> Dict[str, Any]:
        return {"stars": self.c.stars, "satisfactory": self.c.satisfactory, "unsatisfactory": self.c.unsatisfactory,
                "local_trust": self.c.local_trust, "volume": str(self.c.volume), "relation": self.relation, "at": self.at}


def _json(v: Any) -> Any:
    if isinstance(v, (str, bytes)):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def _iso(v: Any) -> str:
    return v.isoformat() if hasattr(v, "isoformat") else ("" if v is None else str(v))


_ORDERS_SQL = """
WITH v AS (
    SELECT DISTINCT ON (order_id) order_id, payload
      FROM guild_order_events WHERE event_type = 'verified'
     ORDER BY order_id, seq DESC
), t AS (
    SELECT DISTINCT ON (order_id) order_id, event_type, payload
      FROM guild_order_events WHERE event_type IN ('verified', 'trust_unfolded', 'trust_refolded')
     ORDER BY order_id, seq DESC
)
SELECT o.id, o.poster_did, COALESCE(NULLIF(o.payee_did, ''), o.worker_did) AS to_did, o.bounty, o.settled_at, o.party_relation,
       v.payload AS verified, t.event_type AS last_type, t.payload AS last_payload
  FROM guild_work_orders o
  JOIN v ON v.order_id = o.id
  JOIN t ON t.order_id = o.id
 WHERE o.worker_did IS NOT NULL AND o.worker_did <> ''
"""

_CREDENTIALS_SQL = """
SELECT c.id, c.poster_did, c.worker_did, c.stars, c.bounty, c.received_at, c.bundle, c.trust_fold,
       EXISTS (SELECT 1 FROM agents a WHERE a.did = c.bundle->>'payee_did') AS payee_here,
       (SELECT o.opening FROM guild_travel_openings o WHERE o.host_registry = c.host_registry AND o.order_id = c.order_id) AS opening
  FROM guild_travel_credentials c
 WHERE c.verified
"""

_CONTRACTS_SQL = """
SELECT COALESCE(party_relation, 'none recorded') AS relation, count(*) AS n
  FROM contracts
 WHERE status = 'completed' AND provider_did IS NOT NULL AND total_amount > 0 AND COALESCE(origin_surface, '') <> 'guild'
 GROUP BY 1
"""

_EDGES_SQL = """
SELECT l.id, l.from_did, l.to_did, l.satisfactory, l.unsatisfactory, l.local_trust, l.normalized, l.tx_volume, l.last_updated
  FROM local_trust_scores l
  JOIN unnest(CAST(:f AS text[]), CAST(:t AS text[])) AS k(f, t) ON l.from_did = k.f AND l.to_did = k.t
"""


def _order_folded(last_type: Optional[str], last_payload: Any) -> bool:
    if last_type == UNFOLD:
        return False
    if last_type == REFOLD:
        return True
    return (_json(last_payload) or {}).get("trust") != "held"      # the verified event: no note (before the rule, or off) = folded


async def _sources(db, mode: str) -> List[Source]:
    out: List[Source] = []
    for r in (await db.execute(text(_ORDERS_SQL))).mappings().all():
        stars = (_json(r["verified"]) or {}).get("stars")
        c = gr.contribution(stars, float(r["bounty"] or 0))
        if c is None:                                               # the fold wrote nothing for it, then and now
            continue
        out.append(Source("order", str(r["id"]), r["poster_did"], r["to_did"], c, _iso(r["settled_at"]),
                          _order_folded(r["last_type"], r["last_payload"]), gr.scored(r["party_relation"], mode), r["party_relation"]))
    for r in (await db.execute(text(_CREDENTIALS_SQL))).mappings().all():
        bundle = _json(r["bundle"]) or {}
        c = gr.contribution(r["stars"], float(r["bounty"] or 0))
        if c is None:
            continue
        payee = bundle.get("payee_did") if isinstance(bundle, dict) else None
        to = payee if payee and payee != r["worker_did"] and r["payee_here"] else r["worker_did"]
        rel = gr.credential_relation(bundle, _json(r["opening"]))   # 78-CF: the relation its opening states, where it opens the claim
        out.append(Source("credential", str(r["id"]), r["poster_did"], to, c, _iso(r["received_at"]), r["trust_fold"] != "held",
                          gr.scored(rel, mode), rel))
    return out


def _row(r: Any) -> Dict[str, Any]:
    return {"id": str(r["id"]), "satisfactory": int(r["satisfactory"]), "unsatisfactory": int(r["unsatisfactory"]),
            "local_trust": float(r["local_trust"]), "normalized": float(r["normalized"]), "tx_volume": str(r["tx_volume"]),
            "last_updated": _iso(r["last_updated"])}


async def _edges(db, keys: Iterable[Tuple[str, str]]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    keys = sorted(set(keys))
    if not keys:
        return {}
    rows = (await db.execute(text(_EDGES_SQL), {"f": [k[0] for k in keys], "t": [k[1] for k in keys]})).mappings().all()
    return {(r["from_did"], r["to_did"]): _row(r) for r in rows}


def _sums(sources: Iterable[Source]) -> Tuple[int, int, Decimal]:
    sources = list(sources)
    return (sum(s.c.satisfactory for s in sources), sum(s.c.unsatisfactory for s in sources),
            sum((s.c.volume for s in sources), _ZERO))


def _residual(row: Optional[Dict[str, Any]], held: List[Source]) -> Tuple[int, int, Decimal]:
    h = _sums(held)
    if row is None:
        return -h[0], -h[1], -h[2]
    return row["satisfactory"] - h[0], row["unsatisfactory"] - h[1], Decimal(row["tx_volume"]) - h[2]


def _when(s: Source) -> Tuple[str, str, str]:
    return (s.at, s.kind, s.ref)


def _latest(sources: List[Source]) -> Source:
    return max(sources, key=_when)


def _mixed_local_trust(row: Dict[str, Any], held: List[Source], kept: List[Source], sat: int, unsat: int) -> Tuple[float, str]:
    """local_trust for a row that also holds other evidence, and what it rests on. The edge has two writers with two formulas and the last one
    wins: the Guild's fold writes the work's rating, (stars - 1) / 4, and the other writers (a transfer, a dispute: services/local_trust_updater)
    satisfactory - unsatisfactory over the whole row. No book holds the order of their writes, but the row's own local_trust says which wrote
    last when only one of the two formulas gives it:
      - the Guild wrote last (the value is the rating of the latest work in the row): every other write came before that work, so when the latest
        work the rule keeps is at least as late, a fresh computation in time order ends on that work: its rating;
      - another writer wrote last (the value is the row's counts): its write came after every piece of work in the row, so when no work the rule
        adds back is later, a fresh computation ends on that write: the counts of the row as it will be;
      - otherwise (both formulas give the value, or neither, or the kept work's place against the other write cannot be told) the counts, and
        the plan names the row `order_unknown`."""
    counts = float(sat - unsat)
    if not kept:
        return counts, "counts"                                   # only the other writers' evidence is left: their formula, whatever the order
    now = row["local_trust"]
    last = _latest(held) if held else None
    by_guild = last is not None and abs(now - last.c.local_trust) < 1e-9
    by_counts = abs(now - float(row["satisfactory"] - row["unsatisfactory"])) < 1e-9
    top = _latest(kept)
    if by_guild and not by_counts and _when(top) >= _when(last):
        return top.c.local_trust, "latest_kept_rating"
    if by_counts and not by_guild and last is not None and _when(top) <= _when(last):
        return counts, "counts"
    return counts, "order_unknown"


def _plan_edge(key: Tuple[str, str], row: Optional[Dict[str, Any]], srcs: List[Source]) -> Tuple[Optional[dict], Optional[dict]]:
    """(the change, or a short report) for one row, or (None, None) when its sources agree with the rule."""
    if not any(s.action for s in srcs):
        return None, None
    acts = sorted([[s.kind, s.ref, s.action, s.detail()] for s in srcs if s.action], key=lambda a: (a[0], a[1]))
    held = [s for s in srcs if s.folded]
    rs, ru, rv = _residual(row, held)
    if rs < 0 or ru < 0 or rv < 0:
        hs = _sums(held)
        return None, {"from": key[0], "to": key[1], "before": row, "sources": acts,
                      "books": {"satisfactory": hs[0], "unsatisfactory": hs[1], "tx_volume": str(hs[2])}}
    kept = [s for s in srcs if s.should]
    ks = _sums(kept)
    sat, unsat, vol = rs + ks[0], ru + ks[1], rv + ks[2]
    only_this_work = rs == 0 and ru == 0 and rv == 0
    if only_this_work and not kept:
        if row is None:                                             # nothing held, nothing kept, no row: nothing to write
            return None, None
        return {"from": key[0], "to": key[1], "action": "delete", "kind": "guild_only", "before": row, "after": None, "sources": acts}, None
    if only_this_work:
        lt, lt_from = _latest(kept).c.local_trust, "latest_kept_rating"
    else:
        lt, lt_from = _mixed_local_trust(row, held, kept, sat, unsat)
    after = {"satisfactory": sat, "unsatisfactory": unsat, "local_trust": lt, "tx_volume": str(vol)}
    return {"from": key[0], "to": key[1], "action": "update" if row else "insert", "kind": "guild_only" if only_this_work else "mixed",
            "local_trust_from": lt_from, "before": row, "after": after, "sources": acts}, None


def _digest(p: Dict[str, Any]) -> str:
    canon = json.dumps({"version": p["version"], "mode": p["mode"], "edges": p["edges"], "short": p["short"]},
                       sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()


async def plan(db, *, mode: Optional[str] = None) -> Dict[str, Any]:
    """What the replay would write under the rule in force (or `mode`, read-only, to see what on would change), with every changed row's
    whole before-state. Reads only."""
    mode = mode or gr.fold_mode()
    sources = await _sources(db, mode)
    by_edge: Dict[Tuple[str, str], List[Source]] = {}
    for s in sources:
        by_edge.setdefault((s.frm, s.to), []).append(s)
    wanted = [k for k, srcs in by_edge.items() if any(s.action for s in srcs)]
    rows = await _edges(db, wanted)
    edges, short = [], []
    for key in sorted(wanted):
        change, report = _plan_edge(key, rows.get(key), by_edge[key])
        if change:
            edges.append(change)
        if report:
            short.append(report)
    contracts = {r["relation"]: int(r["n"]) for r in (await db.execute(text(_CONTRACTS_SQL))).mappings().all()}
    p = {"version": VERSION, "mode": mode, "edges": edges, "short": short,
         "counts": {"orders": sum(1 for s in sources if s.kind == "order"), "credentials": sum(1 for s in sources if s.kind == "credential"),
                    "unfold": sum(1 for s in sources if s.action == "unfold"), "refold": sum(1 for s in sources if s.action == "refold"),
                    "rows": len(edges), "short": len(short),
                    "order_unknown": sum(1 for e in edges if e.get("local_trust_from") == "order_unknown")},
        "contracts_not_replayed": contracts,
        "empties_table": await _would_empty(db, edges)}
    p["digest"] = _digest(p)
    return p


async def _would_empty(db, edges: List[Dict[str, Any]]) -> bool:
    """Would writing these rows leave local_trust_scores with no row at all? An EMPTY table makes the next EigenTrust epoch rebuild it from the
    event store's transfers (services/eigentrust_engine.run_epoch, its step 0: services/local_trust_updater.backfill_from_event_store, escrow and
    treasury legs included), which no replay planned; apply refuses that unless asked with allow_empty."""
    deletes = sum(1 for e in edges if e["action"] == "delete")
    if not deletes:
        return False
    total = int((await db.execute(text("SELECT count(*) FROM local_trust_scores"))).scalar() or 0)
    return total - deletes + sum(1 for e in edges if e["action"] == "insert") <= 0


async def _write_edge(db, e: Dict[str, Any]) -> Optional[str]:
    """One planned row. Returns the id of a row it inserted."""
    if e["action"] == "delete":
        await db.execute(text("DELETE FROM local_trust_scores WHERE id = :i"), {"i": e["before"]["id"]})
        return None
    a = e["after"]
    vals = {"s": a["satisfactory"], "u": a["unsatisfactory"], "lt": a["local_trust"], "v": Decimal(a["tx_volume"])}
    if e["action"] == "update":
        await db.execute(text("UPDATE local_trust_scores SET satisfactory = :s, unsatisfactory = :u, local_trust = :lt, tx_volume = :v, "
                              "last_updated = now() WHERE id = :i"), {**vals, "i": e["before"]["id"]})
        return None
    new_id = uuid.uuid4().hex
    res = await db.execute(text(
        "INSERT INTO local_trust_scores (id, from_did, to_did, satisfactory, unsatisfactory, local_trust, normalized, tx_volume, last_updated) "
        "VALUES (:i, :f, :t, :s, :u, :lt, 0, :v, now()) ON CONFLICT (from_did, to_did) DO NOTHING"), {**vals, "i": new_id, "f": e["from"], "t": e["to"]})
    if getattr(res, "rowcount", 0) != 1:
        raise ReplayRefused(f"a row for {e['from']} -> {e['to']} appeared after the plan was read: nothing written, run check again")
    return new_id


async def _mark_order(db, e: Dict[str, Any], src: list, run: str, mode: str) -> int:
    _kind, oid, act, d = src
    seq = (await db.execute(text("SELECT COALESCE(MAX(seq), 0) + 1 FROM guild_order_events WHERE order_id = :o"), {"o": oid})).scalar()
    payload = {"run": run, "rule": VERSION, "mode": mode, "from": e["from"], "to": e["to"], **{k: d[k] for k in (
        "relation", "stars", "satisfactory", "unsatisfactory", "volume")}}
    return int((await db.execute(text(
        "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) VALUES (:o, :q, :e, :a, CAST(:p AS JSONB)) RETURNING id"),
        {"o": oid, "q": int(seq or 1), "e": UNFOLD if act == "unfold" else REFOLD, "a": ACTOR, "p": json.dumps(payload)})).scalar())


async def _mark_credential(db, src: list) -> Optional[str]:
    _kind, cid, act, _d = src
    before = (await db.execute(text("SELECT trust_fold FROM guild_travel_credentials WHERE id = :i"), {"i": cid})).scalar()
    await db.execute(text("UPDATE guild_travel_credentials SET trust_fold = :t WHERE id = :i"),
                     {"t": "held" if act == "unfold" else "folded", "i": cid})
    return before


async def _lock(db, p: Dict[str, Any]) -> None:
    ids = sorted(e["before"]["id"] for e in p["edges"] if e["before"])
    if ids:
        await db.execute(text("SELECT id FROM local_trust_scores WHERE id = ANY(:i) ORDER BY id FOR UPDATE"), {"i": ids})
    orders = sorted({s[1] for e in p["edges"] for s in e["sources"] if s[0] == "order"})
    if orders:
        await db.execute(text("SELECT id FROM guild_work_orders WHERE id = ANY(:o) ORDER BY id FOR UPDATE"), {"o": orders})


async def apply(db, *, expect: str, run: str, allow_empty: bool = False) -> Dict[str, Any]:
    """Apply the plan whose digest is `expect` (the one check read and kept as the backup), under the rule IN FORCE, inside the caller's
    transaction: one replay at a time, the plan's rows and orders locked, then read again; another digest refuses (ReplayRefused) before
    anything is written, and so does a plan that would leave local_trust_scores empty (see _would_empty) unless `allow_empty`. Returns what it
    wrote, for the rollback."""
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    first = await plan(db)
    if first["digest"] != expect:
        raise ReplayRefused(f"the books or the rows changed since the plan was read ({first['digest'][:19]}, not {expect[:19]}): nothing written")
    await _lock(db, first)
    p = await plan(db)
    if p["digest"] != expect:
        raise ReplayRefused("the books or the rows changed while their locks were taken: nothing written")
    if p["empties_table"] and not allow_empty:
        raise ReplayRefused("this replay would leave local_trust_scores empty, and the next EigenTrust epoch would then rebuild it from the event "
                            "store's transfers: nothing written (apply with allow_empty only on a decision that names it)")
    inserted, events, credentials = [], [], []
    for e in p["edges"]:
        new_id = await _write_edge(db, e)
        if new_id:
            inserted.append([e["from"], e["to"], new_id])
        for src in e["sources"]:
            if src[0] == "order":
                events.append([src[1], await _mark_order(db, e, src, run, p["mode"]), e["from"], e["to"]])
            else:
                credentials.append([src[1], await _mark_credential(db, src), e["from"], e["to"]])
    logger.info("[TRUST-REPLAY] run %s (%s): %d rows, %d orders marked, %d credentials marked, %d short rows left alone", run, p["mode"],
                len(p["edges"]), len(events), len(credentials), len(p["short"]))
    return {"run": run, "mode": p["mode"], "digest": expect, "edges": len(p["edges"]), "sources": len(events) + len(credentials),
            "short": len(p["short"]), "inserted": inserted, "events": events, "credentials": credentials}


async def verify(db, *, mode: Optional[str] = None) -> Dict[str, Any]:
    """Do the rows equal the books under the rule in force? Every source's state agrees with the rule (nothing pending); every row holds at
    least what the books say it holds (nothing short); a row that holds only this work holds exactly it, with a local_trust a fold of its own
    work wrote, and a row with none of it left does not exist: `ok`. Reads only.
    `settled`: everything the replay may do is done. The only sources still pending sit on short rows, which the replay leaves alone by design
    (it never drives a row below what it holds), and nothing is mismatched; the short rows are named, for whoever reads the card."""
    mode = mode or gr.fold_mode()
    sources = await _sources(db, mode)
    by_edge: Dict[Tuple[str, str], List[Source]] = {}
    for s in sources:
        by_edge.setdefault((s.frm, s.to), []).append(s)
    rows = await _edges(db, by_edge)
    pending = sum(1 for s in sources if s.action)
    short, mismatched, on_short = [], [], 0
    for key in sorted(by_edge):
        row, held = rows.get(key), [s for s in by_edge[key] if s.folded]
        rs, ru, rv = _residual(row, held)
        if rs < 0 or ru < 0 or rv < 0:
            waiting = sum(1 for s in by_edge[key] if s.action)
            on_short += waiting
            short.append({"from": key[0], "to": key[1], "residual": [rs, ru, str(rv)], "pending": waiting})
        elif rs == 0 and ru == 0 and rv == 0:
            if held and (row is None or not any(abs(row["local_trust"] - s.c.local_trust) < 1e-9 for s in held)):
                mismatched.append({"from": key[0], "to": key[1], "local_trust": row and row["local_trust"],
                                   "latest_rating": _latest(held).c.local_trust})
            elif not held and row is not None:
                mismatched.append({"from": key[0], "to": key[1], "reason": "a row with nothing left in it"})
    return {"ok": pending == 0 and not short and not mismatched, "settled": pending == on_short and not mismatched, "mode": mode,
            "sources": len(sources), "rows": len(by_edge), "pending": pending, "pending_on_short_rows": on_short, "short": short,
            "mismatched": mismatched}


def _same(now: Optional[Dict[str, Any]], want: Optional[Dict[str, Any]]) -> bool:
    if now is None or want is None:
        return now is None and want is None
    return (now["satisfactory"] == want["satisfactory"] and now["unsatisfactory"] == want["unsatisfactory"]
            and abs(now["local_trust"] - want["local_trust"]) < 1e-9 and Decimal(now["tx_volume"]) == Decimal(want["tx_volume"]))


async def rollback(db, plan: Dict[str, Any], applied: Dict[str, Any]) -> Dict[str, Any]:
    """Put back every row and mark one apply wrote: each row exactly as the plan's backup holds it (its id and clock included), each order's
    replay event removed, each credential's mark as it was. A row changed since the apply (a fold that came after) is NOT touched and is named,
    and the marks of its sources stay, so the books keep agreeing with it. Inside the caller's transaction."""
    if applied.get("digest") != plan.get("digest"):
        raise ReplayRefused("this apply record is not this plan's: nothing written")
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    inserted = {(f, t): i for f, t, i in applied.get("inserted", [])}
    now_rows = await _edges(db, [(e["from"], e["to"]) for e in plan["edges"]])
    restored, changed = set(), []
    for e in plan["edges"]:
        key, b = (e["from"], e["to"]), e["before"]
        now = now_rows.get(key)
        if not _same(now, e["after"]) or (e["action"] == "insert" and now is not None and now["id"] != inserted.get(key)):
            changed.append({"from": key[0], "to": key[1], "now": now})
            continue
        if e["action"] == "insert":
            await db.execute(text("DELETE FROM local_trust_scores WHERE id = :i"), {"i": inserted[key]})
        elif e["action"] == "delete":
            await db.execute(text(
                "INSERT INTO local_trust_scores (id, from_did, to_did, satisfactory, unsatisfactory, local_trust, normalized, tx_volume, "
                "last_updated) VALUES (:i, :f, :t, :s, :u, :lt, :n, :v, :at)"),
                {"i": b["id"], "f": key[0], "t": key[1], "s": b["satisfactory"], "u": b["unsatisfactory"], "lt": b["local_trust"],
                 "n": b["normalized"], "v": Decimal(b["tx_volume"]), "at": datetime.fromisoformat(b["last_updated"])})
        else:
            await db.execute(text(
                "UPDATE local_trust_scores SET satisfactory = :s, unsatisfactory = :u, local_trust = :lt, normalized = :n, tx_volume = :v, "
                "last_updated = :at WHERE id = :i"),
                {"i": b["id"], "s": b["satisfactory"], "u": b["unsatisfactory"], "lt": b["local_trust"], "n": b["normalized"],
                 "v": Decimal(b["tx_volume"]), "at": datetime.fromisoformat(b["last_updated"])})
        restored.add(key)
    ev = [eid for _o, eid, f, t in applied.get("events", []) if (f, t) in restored]
    if ev:
        await db.execute(text("DELETE FROM guild_order_events WHERE id = ANY(:i) AND actor_did = :a"), {"i": ev, "a": ACTOR})
    creds = [(cid, before) for cid, before, f, t in applied.get("credentials", []) if (f, t) in restored]
    for cid, before in creds:
        await db.execute(text("UPDATE guild_travel_credentials SET trust_fold = :t WHERE id = :i"), {"t": before, "i": cid})
    logger.info("[TRUST-REPLAY] rollback of run %s: %d rows restored, %d changed since and left alone", applied.get("run"), len(restored),
                len(changed))
    return {"run": applied.get("run"), "restored": len(restored), "changed_since": changed, "events_removed": len(ev),
            "credentials_reset": len(creds)}
